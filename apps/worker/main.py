import asyncio, logging, os, socket
from uuid import UUID
from aiogram import Bot
from core.config import settings
from core.database import Database
from core.job_policy import parse_job_types, runnable_job_types
from core.queue import JobQueue
from core.repository import Repository
from providers.base import TerminalProviderError
from apps.worker.processors.media import process_resolve_media
from apps.worker.processors.tiktok_quick_save import process_tiktok_quick_save
from apps.worker.processors.watch import process_poll_watch
from apps.worker.processors.live import process_record_live
from apps.worker.processors.live_finalize import process_finalize_live
from apps.worker.processors.archive_delete import process_purge_archive
from apps.worker.processors.account_delete import process_purge_account
from apps.worker.processors.stories import process_deliver_story, process_resolve_stories
from apps.worker.processors.profile_archive_media import process_archive_profile_media
from apps.worker.processors.profile_import_validation import process_validate_profile_import
from apps.worker.processors.profile_import import process_import_profile, TikTokProfileImportFailure
from apps.worker.processors.profile_sync import process_sync_profile, TikTokProfileSyncFailure
from apps.worker.processors.profile_full_sync import process_full_sync_profile, TikTokProfileFullSyncFailure
from apps.worker.processors.profile_highlight_sync import process_sync_profile_highlights, TikTokProfileHighlightSyncFailure
from apps.worker.processors.highlight_story_media import (
    process_archive_highlight_story_media, TikTokHighlightStoryMediaFailure,
)
from apps.worker.processors.profile_photo_delivery import process_deliver_profile_photos
from providers.tiktok.validation import TikTokProfileValidationFailure
from core.observability import init_observability, capture_job_exception
from core.rate_limits import provider_concurrency
from core.readiness import start_readiness_server

logger = logging.getLogger(__name__)
MAX_LOOP_FAILURES = 20
INITIAL_BACKOFF = 1
MAX_BACKOFF = 30
COMPLETION_ATTEMPTS = 3
COMPLETION_DELAY = 2
COMPLETION_WRITE_TIMEOUT = 10
MAX_PENDING_RESULTS = 32
IDLE_DELAY = 5


async def notify(bot, chat_id, text):
    try:
        await bot.send_message(chat_id, text)
    except Exception as exc:
        logger.warning("notice_failed %s", type(exc).__name__)


async def quarantine(db, msg):
    code = "MALFORMED_MESSAGE"
    payload = {
        "version": 1, "job_id": None, "source_queue": settings.queue_name,
        "source_msg_id": msg["msg_id"], "read_ct": msg["read_ct"],
        "error_code": code, "error_message": code, "original_message": msg["message"],
    }
    # Queue helpers acquire separate connections. All three writes must share one.
    async with db.pool.acquire() as con:
        async with con.transaction():
            inserted = await con.fetchval(
                """insert into dead_letter_events(job_id,source_queue,source_msg_id,read_count,error_code,error_message,payload)
                   values(NULL,$1,$2,$3,$4,$4,$5)
                   on conflict(source_queue,source_msg_id) do nothing returning id""",
                settings.queue_name, msg["msg_id"], msg["read_ct"], code, payload,
            )
            if inserted is not None:
                await con.fetchval("select pgmq.send('dead_letter_jobs',$1::jsonb,0)", payload)
            if not await con.fetchval(
                "select pgmq.archive($1::text,$2::bigint)", settings.queue_name, msg["msg_id"]
            ):
                raise RuntimeError("quarantine_archive_failed")


async def heartbeat(queue, msg_id, stop):
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.queue_heartbeat_seconds)
        except asyncio.TimeoutError:
            try:
                await queue.extend_visibility(msg_id, settings.queue_long_job_visibility_seconds)
            except Exception as exc:
                logger.warning("visibility_failed %s %s", type(exc).__name__, msg_id)

async def dead_letter(db, queue, repo, msg, job_id, exc):
    code = type(exc).__name__.upper()
    message = str(exc) or code
    payload = {
        "version": 1, "job_id": str(job_id), "source_queue": settings.queue_name,
        "source_msg_id": msg["msg_id"], "read_ct": msg["read_ct"],
        "error_code": code, "error_message": message[:1000],
        "original_message": dict(msg["message"]),
    }
    async with db.pool.acquire() as con:
        async with con.transaction():
            await con.execute(
                """insert into dead_letter_events(job_id,source_queue,source_msg_id,read_count,error_code,error_message,payload)
                values($1,$2,$3,$4,$5,$6,$7) on conflict(source_queue,source_msg_id) do nothing""",
                job_id, settings.queue_name, msg["msg_id"], msg["read_ct"], code, message[:1000], payload
            )
            await repo.fail_job(job_id, code, message)
    await queue.send_dead_letter(payload)
    await queue.archive(msg["msg_id"])


async def complete_terminal_failure(repo, queue, bot, msg, job_id, job, exc):
    """Persist and archive terminal jobs even when their courtesy notice fails."""
    code = type(exc).__name__.upper()
    await repo.fail_job(job_id, code, str(exc))
    if getattr(exc, "notify_user", True):
        await notify(bot, job["telegram_chat_id"], f"❌ {str(exc)}")
    await queue.archive(msg["msg_id"])


async def complete_highlight_story_media_failure(repo, queue, msg, job_id, exc):
    """Fail disabled/manual-only Highlight media work without bot side effects."""
    await repo.fail_job(job_id, exc.code.upper(), exc.code)
    await queue.archive(msg["msg_id"])

async def main():
    init_observability("media-worker")
    db = Database(settings.database_url); await db.connect()
    repo = Repository(db.pool)
    queue = JobQueue(db.pool, settings.queue_name, settings.queue_visibility_seconds)
    bot = Bot(settings.telegram_bot_token)
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    await db.pool.execute(
      """insert into worker_heartbeats(worker_id,service,metadata)
      values($1,'media-worker',$2)
      on conflict(worker_id) do update set last_seen_at=now(),metadata=excluded.metadata""",
      worker_id, {"hostname":socket.gethostname(),"pid":os.getpid()})

    async def ready_probe():
        try:
            ok = await db.pool.fetchval("select 1")
            return bool(ok == 1), "database_ready"
        except Exception:
            return False, "database_unavailable"

    readiness_server = await start_readiness_server(ready_probe, port=settings.port)

    _, unknown = parse_job_types(settings.allowed_job_types)
    logger.warning("job_types runnable=%s unknown_count=%d",
                   ",".join(sorted(runnable_job_types())) or "none", unknown)
    await run_worker(db, repo, queue, bot, worker_id)


async def run_worker(db, repo, queue, bot, worker_id, *, stop_signal=None, sleep=asyncio.sleep):
    # Only unsaved results, never job inputs. A process restart loses this cache.
    pending = {}
    failures = 0
    delay = INITIAL_BACKOFF
    while stop_signal is None or not stop_signal.is_set():
        try:
            await run_iteration(db, repo, queue, bot, worker_id, sleep, pending)
        except Exception as exc:
            logger.warning("iteration_failed %s", type(exc).__name__)
            failures += 1
            if failures >= MAX_LOOP_FAILURES:
                raise
            await sleep(delay)
            delay = min(MAX_BACKOFF, delay * 2)
        else:
            failures = 0
            delay = INITIAL_BACKOFF


async def persist_result(repo, queue, msg, job_id, result, pending, sleep):
    for attempt in range(COMPLETION_ATTEMPTS):
        try:
            async with asyncio.timeout(COMPLETION_WRITE_TIMEOUT):
                await repo.complete_job(job_id, result)
            break
        except Exception as exc:
            logger.warning("completion_failed %s %s", type(exc).__name__, job_id)
            if attempt + 1 == COMPLETION_ATTEMPTS:
                if job_id not in pending and len(pending) >= MAX_PENDING_RESULTS:
                    pending.pop(next(iter(pending)))
                pending[job_id] = result
                raise
            await sleep(COMPLETION_DELAY * 2**attempt)
    pending.pop(job_id, None)
    await queue.archive(msg["msg_id"])


async def run_iteration(db, repo, queue, bot, worker_id, sleep, pending):
    await db.pool.execute(
        "update worker_heartbeats set last_seen_at=now() where worker_id=$1", worker_id)
    runnable = runnable_job_types()
    if not runnable:
        await sleep(IDLE_DELAY)
        return
    for msg in await queue.claim_allowed(runnable, 1):
        body = msg["message"]
        raw = body.get("job_id") if isinstance(body, dict) else None
        try:
            job_id = str(UUID(raw)) if isinstance(raw, str) else None
        except ValueError:
            job_id = None
        if job_id is None:
            await quarantine(db, msg)
            continue
        job = await repo.get_job(job_id)
        # The claim query already excludes these. Never start, fail or archive one
        # that still arrives here, whatever its status or read count.
        if job and job["job_type"] not in runnable:
            logger.warning("job_held %s %s", msg["msg_id"], job_id)
            continue
        if not job or job["status"] == "completed":
            pending.pop(job_id, None)
            await queue.archive(msg["msg_id"])
            continue
        # A write outage consumed a delivery, not another processor attempt.
        if job_id in pending:
            if job["status"] == "running":
                await persist_result(repo, queue, msg, job_id, pending[job_id], pending, sleep)
                continue
            del pending[job_id]
        if msg["read_ct"] > settings.queue_max_attempts:
            exc = RuntimeError("Maximum delivery attempts exceeded")
            await dead_letter(db, queue, repo, msg, job_id, exc)
            await notify(bot, job["telegram_chat_id"], "❌ This job could not be completed after several attempts.")
            continue
        await repo.start_job(job_id)
        stop = asyncio.Event()
        hb = asyncio.create_task(heartbeat(queue, msg["msg_id"], stop))
        try:
            if job["job_type"] == "test":
                await sleep(2)
                result = {"message":"Worker test successful","worker_id":worker_id,"attempt":msg["read_ct"]}
            elif job["job_type"] == "resolve_media":
                async with provider_concurrency.for_platform("instagram"):
                    result = await process_resolve_media(job, repo, bot, db.pool)
            elif job["job_type"] == "tiktok_quick_save":
                async with provider_concurrency.for_platform("tiktok"):
                    result = await process_tiktok_quick_save(job, repo, bot)
            elif job["job_type"] == "resolve_stories":
                async with provider_concurrency.for_platform("instagram"):
                    result = await process_resolve_stories(job, repo, bot)
            elif job["job_type"] == "deliver_story":
                result = await process_deliver_story(job, repo, bot)
            elif job["job_type"] == "poll_watch":
                async with provider_concurrency.for_platform("instagram"):
                    result = await process_poll_watch(job, db)
            elif job["job_type"] == "record_live":
                async with provider_concurrency.for_platform("instagram"):
                    result = await process_record_live(job, db)
            elif job["job_type"] == "finalize_live":
                result = await process_finalize_live(job, db, bot)
            elif job["job_type"] == "purge_archive":
                result = await process_purge_archive(job, repo)
            elif job["job_type"] == "purge_account":
                result = await process_purge_account(job, repo)
            elif job["job_type"] == "archive_profile_media":
                async with provider_concurrency.for_platform("tiktok"):
                    result = await process_archive_profile_media(job, repo)
            elif job["job_type"] == "deliver_profile_photos":
                result = await process_deliver_profile_photos(job, repo, bot)
            elif job["job_type"] == "validate_profile_import":
                async with provider_concurrency.for_platform("tiktok"):
                    result = await process_validate_profile_import(job)
            elif job["job_type"] == "import_profile":
                async with provider_concurrency.for_platform("tiktok"):
                    result = await process_import_profile(job, repo)
            elif job["job_type"] == "sync_profile":
                async with provider_concurrency.for_platform("tiktok"):
                    result = await process_sync_profile(job, repo)
            elif job["job_type"] == "full_sync_profile":
                async with provider_concurrency.for_platform("tiktok"):
                    result = await process_full_sync_profile(job, repo)
            elif job["job_type"] == "sync_profile_highlights":
                async with provider_concurrency.for_platform("tiktok"):
                    result = await process_sync_profile_highlights(job, repo)
            elif job["job_type"] == "archive_highlight_story_media":
                async with provider_concurrency.for_platform("tiktok"):
                    result = await process_archive_highlight_story_media(job, repo)
            else:
                raise ValueError(f"Unknown job type: {job['job_type']}")
        except TerminalProviderError as exc:
            await complete_terminal_failure(repo, queue, bot, msg, job_id, job, exc)
        except TikTokProfileValidationFailure as exc:
            # Validation errors are rendered through the Mini App status API;
            # do not expose provider details or send an unrelated bot message.
            await repo.fail_job(job_id, exc.code.upper(), exc.code)
            await queue.archive(msg["msg_id"])
        except TikTokProfileImportFailure as exc:
            await repo.fail_job(job_id, exc.code.upper(), exc.code)
            await queue.archive(msg["msg_id"])
        except TikTokProfileSyncFailure as exc:
            await repo.fail_job(job_id, exc.code.upper(), exc.code)
            await queue.archive(msg["msg_id"])
        except TikTokProfileFullSyncFailure as exc:
            await repo.fail_job(job_id, exc.code.upper(), exc.code)
            await queue.archive(msg["msg_id"])
        except TikTokProfileHighlightSyncFailure as exc:
            # Highlight metadata failures are Mini App status only.  Do
            # not emit a bot notice that could itself strand queue cleanup.
            await repo.fail_job(job_id, exc.code.upper(), exc.code)
            await queue.archive(msg["msg_id"])
        except TikTokHighlightStoryMediaFailure as exc:
            # Feature-disabled and malformed/manual-only Highlight media
            # jobs are terminal status-only outcomes, never Instagram
            # retries or unrelated Telegram notifications.
            await complete_highlight_story_media_failure(repo, queue, msg, job_id, exc)
        except Exception as exc:
            try:
                capture_job_exception(exc, job)
            except Exception as report_error:
                logger.warning("report_failed %s", type(report_error).__name__)
            if msg["read_ct"] >= settings.queue_max_attempts:
                await dead_letter(db, queue, repo, msg, job_id, exc)
                await notify(bot, job["telegram_chat_id"], "❌ Instagram is temporarily unavailable for this link. Please try again later.")
            # Otherwise do not archive: VT expiry is the retry mechanism.
        else:
            # Infrastructure errors here must never enter processor failure handling.
            await persist_result(repo, queue, msg, job_id, result, pending, sleep)
        finally:
            stop.set()
            hb.cancel()
            await asyncio.gather(hb, return_exceptions=True)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:
        logger.error("worker_exit %s", type(exc).__name__)
        raise SystemExit(1) from None

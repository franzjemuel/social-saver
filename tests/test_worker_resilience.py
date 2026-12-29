import asyncio
from contextlib import nullcontext
from unittest.mock import AsyncMock, Mock, call
from uuid import uuid4

import pytest

from apps.worker import main as worker

pytestmark = pytest.mark.asyncio
MARKER = "private-marker"
JOB = str(uuid4())


def message(mid=1, attempt=1):
    return dict(msg_id=mid, read_ct=attempt, message={"job_id": JOB, "extra": MARKER})


class Harness:
    def __init__(self, monkeypatch):
        self.db = Mock()
        self.db.pool.execute = AsyncMock()
        self.con = Mock(execute=AsyncMock(), fetchval=AsyncMock(return_value=True))
        self.con.transaction.return_value = nullcontext()
        self.db.pool.acquire.return_value = nullcontext(self.con)
        self.queue, self.repo, self.bot = AsyncMock(), AsyncMock(), AsyncMock()
        self.job = dict(status="queued", job_type="purge_archive", telegram_chat_id=123, input=MARKER)
        self.repo.get_job.return_value = self.job
        self.process = AsyncMock(return_value={"ok": True})
        monkeypatch.setattr(worker, "process_purge_archive", self.process)
        self.report = Mock()
        monkeypatch.setattr(worker, "capture_job_exception", self.report)
        self.sleep = AsyncMock()

    async def run(self, *events):
        stop = asyncio.Event()
        pending = iter(events)

        async def claim(job_types, qty):
            assert qty == 1
            event = next(pending)
            if self.queue.claim_allowed.await_count == len(events):
                stop.set()
            if isinstance(event, BaseException):
                raise event
            return [] if event is None else [event]

        self.queue.claim_allowed.side_effect = claim
        await worker.run_worker(self.db, self.repo, self.queue, self.bot, "worker",
                                stop_signal=stop, sleep=self.sleep)


@pytest.fixture
def h(monkeypatch):
    return Harness(monkeypatch)


@pytest.mark.parametrize("body", [{}, {"job_id": None}, {"job_id": 1}, {"job_id": MARKER},
                                  [], MARKER, 42, None])
async def test_quarantine(h, body):
    await h.run(dict(message(), message=body))
    insert, send, archive = h.con.fetchval.await_args_list
    assert "dead_letter_events" in insert.args[0]
    assert "pgmq.send" in send.args[0] and "pgmq.archive" in archive.args[0]
    payload = send.args[1]
    assert payload == insert.args[-1]
    assert payload["job_id"] is None and payload["error_code"] == "MALFORMED_MESSAGE"
    assert payload["original_message"] == body
    h.con.transaction.assert_called_once()
    h.repo.get_job.assert_not_awaited()
    h.repo.fail_job.assert_not_awaited()
    h.bot.send_message.assert_not_awaited()
    h.process.assert_not_awaited()


async def test_next_job_and_canonical_uuid(h):
    await h.run(dict(message(), message=[]), dict(message(2), message={"job_id": JOB.upper()}))
    h.repo.get_job.assert_awaited_once_with(JOB)
    h.repo.complete_job.assert_awaited_once_with(JOB, {"ok": True})
    h.queue.archive.assert_awaited_once_with(2)


async def test_missing_job(h):
    h.repo.get_job.return_value = None
    await h.run(message())
    h.queue.archive.assert_awaited_once_with(1)
    h.queue.send_dead_letter.assert_not_awaited()
    h.db.pool.acquire.assert_not_called()


@pytest.mark.parametrize("attempt", [4, 3])
async def test_blocked_notice(h, attempt):
    h.bot.send_message.side_effect = RuntimeError(MARKER)
    if attempt == 3:
        h.process.side_effect = [ValueError(), {}]
    await h.run(message(1, attempt), message(2))
    h.queue.send_dead_letter.assert_awaited_once()
    h.bot.send_message.assert_awaited_once()
    assert h.queue.archive.await_args_list == [call(1), call(2)]
    h.repo.complete_job.assert_awaited_once()
    h.sleep.assert_not_awaited()


@pytest.mark.parametrize("always", [False, True])
async def test_visibility_retries(h, monkeypatch, always):
    monkeypatch.setattr(worker.settings, "queue_heartbeat_seconds", 0)
    twice = asyncio.Event()

    async def extend(*args):
        if h.queue.extend_visibility.await_count >= 2:
            twice.set()
            if not always:
                return
        raise OSError(MARKER)

    async def process(*args):
        await asyncio.wait_for(twice.wait(), 1)
        return {"ok": True}

    h.queue.extend_visibility.side_effect = extend
    h.process.side_effect = process
    await h.run(message())
    h.repo.complete_job.assert_awaited_once_with(JOB, {"ok": True})
    h.queue.archive.assert_awaited_once_with(1)
    h.sleep.assert_not_awaited()


async def test_backoff_and_recovery(h):
    h.repo.get_job.side_effect = [OSError(), h.job, h.job]
    await h.run(OSError(), OSError(), message(), message(2), OSError(), message(3))
    assert h.sleep.await_args_list == [call(1), call(2), call(4), call(1)]
    assert h.repo.complete_job.await_count == 2


async def test_sustained_outage(h):
    with pytest.raises(OSError):
        await h.run(*[OSError() for _ in range(20)])
    assert h.sleep.await_args_list == [call(n) for n in [1, 2, 4, 8, 16] + [30] * 14]


async def test_idle_resets_failures(h):
    await h.run(*[OSError() for _ in range(19)], None, OSError())
    assert h.sleep.await_args_list[-1] == call(1)


@pytest.mark.parametrize("recover", [True, False])
async def test_completion(h, recover):
    h.repo.complete_job.side_effect = [OSError(), OSError(), None if recover else OSError()]
    await h.run(message(attempt=3))
    h.process.assert_awaited_once()
    assert h.repo.complete_job.await_count == 3
    assert h.queue.archive.await_count == int(recover)
    assert h.sleep.await_count == (2 if recover else 3)
    h.repo.fail_job.assert_not_awaited()
    h.queue.send_dead_letter.assert_not_awaited()
    h.bot.send_message.assert_not_awaited()


async def test_archive_redelivery(h):
    async def complete(*args):
        h.job["status"] = "completed"

    h.repo.complete_job.side_effect = complete
    h.queue.archive.side_effect = [OSError(), True]
    await h.run(message(attempt=3), message(attempt=4))
    assert h.job["status"] == "completed"
    h.process.assert_awaited_once()
    assert h.queue.archive.await_count == 2
    h.repo.fail_job.assert_not_awaited()
    h.bot.send_message.assert_not_awaited()


async def test_database_error_in_handler(h):
    h.process.side_effect = [ValueError(), {}]
    h.repo.fail_job.side_effect = OSError()
    await h.run(message(attempt=3), message(2))
    h.sleep.assert_awaited_once_with(1)
    h.queue.archive.assert_awaited_once_with(2)


async def test_reporter_and_redaction(h, caplog):
    h.report.side_effect = RuntimeError(MARKER)
    h.process.side_effect = [ValueError(MARKER), {}]
    h.bot.send_message.side_effect = PermissionError(MARKER)
    await h.run(OSError(MARKER), message(attempt=3), message(2))
    h.queue.send_dead_letter.assert_awaited_once()
    h.repo.complete_job.assert_awaited_once()
    assert "report_failed RuntimeError" in caplog.text
    assert "notice_failed PermissionError" in caplog.text
    assert "iteration_failed OSError" in caplog.text
    assert MARKER not in caplog.text and "123" not in caplog.text


async def test_cancel_stops_heartbeat(h):
    entered = asyncio.Event()

    async def process(*args):
        entered.set()
        await asyncio.Event().wait()

    h.process.side_effect = process
    task = asyncio.create_task(h.run(message()))
    await entered.wait()
    beats = [t for t in asyncio.all_tasks() if t.get_coro().__name__ == "heartbeat"]
    assert len(beats) == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert beats[0].done()
    h.queue.archive.assert_not_awaited()


@pytest.mark.parametrize("attempt", [2, 3])
async def test_unsaved_result_recovered_on_redelivery(h, attempt):
    h.job["status"] = "running"
    h.repo.complete_job.side_effect = [OSError(), OSError(), OSError(), None]
    await h.run(message(attempt=attempt), None, message(attempt=attempt + 1))
    assert h.sleep.await_args_list == [call(2), call(4), call(1)]
    assert h.repo.complete_job.await_args_list == [call(JOB, {"ok": True})] * 4
    h.process.assert_awaited_once()
    h.repo.start_job.assert_awaited_once()
    h.queue.archive.assert_awaited_once_with(1)
    h.repo.fail_job.assert_not_awaited()
    h.queue.send_dead_letter.assert_not_awaited()
    h.bot.send_message.assert_not_awaited()


async def test_sustained_completion_outage(h):
    h.job["status"] = "running"
    h.repo.complete_job.side_effect = OSError()
    with pytest.raises(OSError):
        await h.run(*(message(attempt=n) for n in range(3, 23)))
    assert h.repo.complete_job.await_count == 60
    h.process.assert_awaited_once()
    h.repo.fail_job.assert_not_awaited()
    h.queue.archive.assert_not_awaited()
    h.queue.send_dead_letter.assert_not_awaited()
    h.bot.send_message.assert_not_awaited()


async def test_cancel_during_completion_backoff(h):
    h.repo.complete_job.side_effect = OSError()
    h.sleep.side_effect = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await h.run(message(attempt=3))
    h.repo.complete_job.assert_awaited_once()
    h.queue.archive.assert_not_awaited()
    assert not any(t.get_coro().__name__ == "heartbeat" for t in asyncio.all_tasks())


async def test_completion_timeout_is_bounded(h, monkeypatch):
    monkeypatch.setattr(worker, "COMPLETION_WRITE_TIMEOUT", 0)

    async def hang(*args):
        await asyncio.Event().wait()

    h.repo.complete_job.side_effect = hang
    await h.run(message(attempt=3))
    assert h.repo.complete_job.await_count == 3
    h.queue.archive.assert_not_awaited()
    h.repo.fail_job.assert_not_awaited()

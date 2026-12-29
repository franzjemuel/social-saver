"""Default-safe job allowlist and paid-provider switches. No network or database."""
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException

from apps.api import main as api
from apps.bot import main as bot_main
from apps.worker import main as worker
from apps.worker.processors import stories as stories_processor
from apps.worker.processors import watch as watch_processor
from core import job_policy, paid_providers
from core.config import Settings, settings
from core.job_policy import JOB_TYPES
from core.paid_providers import (
    APIFY_INSTAGRAM_STORIES, APIFY_TIKTOK_HIGHLIGHTS, PaidProviderSwitches, switches,
)
from core.queue import JobQueue
from providers.instagram.apify_stories import ApifyInstagramStoriesProvider, PublicStoryProviderError
from providers.tiktok.apify_highlights import ApifyTikTokHighlightsPoc, LiveHighlightsCallNotAuthorized

ROOT = Path(__file__).resolve().parents[1]
JOB = str(uuid4())
IDENTITY = {"app_user_id": "tenant", "telegram_user_id": 1}
STORY_SWITCHES = ("paid_providers_enabled", "paid_apify_instagram_stories_enabled")


@pytest.fixture
def allow(monkeypatch):
    def set_types(*names):
        monkeypatch.setattr(settings, "allowed_job_types", ",".join(names))
    return set_types


@pytest.fixture
def network(monkeypatch):
    """Record any HTTP client construction and refuse it."""
    client = Mock(side_effect=AssertionError("network client was created"))
    monkeypatch.setattr(httpx, "AsyncClient", client)
    monkeypatch.setattr(settings, "apify_api_token", "configured-token")
    return client


# --- Settings ---------------------------------------------------------------

def test_defaults_allow_nothing(monkeypatch):
    for name in ("ALLOWED_JOB_TYPES", *PaidProviderSwitches.model_fields):
        monkeypatch.delenv(name.upper(), raising=False)
    defaults = Settings(_env_file=None, apify_api_token="configured-token")
    assert job_policy.parse_job_types(defaults.allowed_job_types) == (frozenset(), 0)
    assert not any(PaidProviderSwitches(_env_file=None).model_dump().values())


@pytest.mark.parametrize("raw,expected", [
    ("", ((), 0)), (" , ", ((), 0)),
    (" test, import_profile ,test", (("test", "import_profile"), 0)),
    ("test,import_profle", ((), 1)), ("*", ((), 1)), ("all", ((), 1)), ("TEST", ((), 1)),
])
def test_allowlist_parsing_fails_closed(raw, expected):
    assert job_policy.parse_job_types(raw) == (frozenset(expected[0]), expected[1])


@pytest.mark.parametrize("raw,on", [
    ("true", True), ("1", True), (" On ", True),
    ("", False), ("false", False), ("0", False), ("maybe", False), ("truee", False),
])
def test_paid_switch_values(monkeypatch, raw, on):
    monkeypatch.setenv("PAID_PROVIDERS_ENABLED", raw)
    assert PaidProviderSwitches(_env_file=None).paid_providers_enabled is on


@pytest.mark.parametrize("provider", [APIFY_INSTAGRAM_STORIES, APIFY_TIKTOK_HIGHLIGHTS])
def test_paid_provider_needs_global_and_own_switch(monkeypatch, provider):
    own = f"paid_{provider}_enabled"
    assert own in PaidProviderSwitches.model_fields
    for global_on, own_on in ((False, False), (True, False), (False, True)):
        monkeypatch.setattr(switches, "paid_providers_enabled", global_on)
        monkeypatch.setattr(switches, own, own_on)
        assert not paid_providers.paid_provider_enabled(provider)
    monkeypatch.setattr(switches, "paid_providers_enabled", True)
    assert paid_providers.paid_provider_enabled(provider)
    other = ({APIFY_INSTAGRAM_STORIES, APIFY_TIKTOK_HIGHLIGHTS} - {provider}).pop()
    assert not paid_providers.paid_provider_enabled(other)
    assert not paid_providers.paid_provider_enabled("unknown")


def test_job_types_match_worker_dispatch():
    source = (ROOT / "apps/worker/main.py").read_text()
    assert set(re.findall(r'job\["job_type"\] == "(\w+)"', source)) == JOB_TYPES


# --- Paid calls -------------------------------------------------------------

@pytest.mark.parametrize("on", [(), STORY_SWITCHES[:1], STORY_SWITCHES[1:]])
async def test_token_alone_never_reaches_apify(monkeypatch, network, on):
    for name in on:
        monkeypatch.setattr(switches, name, True)
    with pytest.raises(PublicStoryProviderError, match="not enabled"):
        await ApifyInstagramStoriesProvider("configured-token", "actor").resolve("nasa")
    with pytest.raises(PublicStoryProviderError, match="not enabled"):
        await stories_processor.process_resolve_stories(
            {"id": JOB, "input": {"target": "nasa"}, "telegram_chat_id": 1}, AsyncMock(), AsyncMock())
    network.assert_not_called()


async def test_highlights_adapter_needs_paid_switches_too(monkeypatch, network):
    monkeypatch.setenv("SOCIAL_SAVER_HIGHLIGHTS_POC_LIVE", "1")
    client = ApifyTikTokHighlightsPoc("configured-token", max_charge_usd=0.10)
    with pytest.raises(LiveHighlightsCallNotAuthorized, match="not enabled"):
        await client.discover("example_user", live_authorized=True)
    network.assert_not_called()


async def test_network_guard_detects_an_enabled_call(network, paid_providers_on):
    """Negative control: the zero-call assertions above would fail without the gate."""
    with pytest.raises(AssertionError, match="network client was created"):
        await ApifyInstagramStoriesProvider("configured-token", "actor").resolve("nasa")


def watch_service(monkeypatch, mode):
    service = AsyncMock()
    service.get.return_value = {
        "id": "watch", "user_id": "user", "status": "active", "platform": "instagram",
        "target_key": "1", "target_display": "nasa", "content_mode": mode,
        "cursor": {"stories": {"initialized": True, "recent_story_ids": ["9"]}},
    }
    monkeypatch.setattr(watch_processor, "WatchService", lambda pool: service)
    posts = Mock()
    posts.return_value.discover = AsyncMock(return_value=([], {"initialized": True}))
    monkeypatch.setattr(watch_processor, "InstagramWatchProvider", posts)
    return service, posts


async def poll():
    return await watch_processor.process_poll_watch(
        {"input": {"watch_id": "watch"}}, SimpleNamespace(pool=None))


async def test_stories_watch_is_skipped_without_counting_a_failure(monkeypatch, network):
    service, posts = watch_service(monkeypatch, "stories")
    assert await poll() == {"skipped": True, "reason": "CONTENT_DISABLED"}
    service.update_poll.assert_not_awaited()
    posts.assert_not_called()
    network.assert_not_called()


async def test_mixed_watch_still_polls_posts_and_keeps_story_cursor(monkeypatch, network):
    service, posts = watch_service(monkeypatch, "both")
    await poll()
    posts.return_value.discover.assert_awaited_once()
    (_, cursor), kwargs = service.update_poll.await_args
    assert cursor == {"stories": {"initialized": True, "recent_story_ids": ["9"]},
                      "posts": {"initialized": True}}
    assert kwargs == {"new_items": 0}
    network.assert_not_called()


async def test_watch_does_not_pay_for_stories_it_cannot_deliver(
        monkeypatch, network, allow, paid_providers_on):
    allow("poll_watch", "resolve_media")
    watch_service(monkeypatch, "stories")
    assert (await poll())["skipped"] is True
    network.assert_not_called()


# --- Worker -----------------------------------------------------------------

def worker_fakes(job_type, status="queued"):
    db, queue, repo, bot = Mock(), AsyncMock(), AsyncMock(), AsyncMock()
    db.pool.execute = AsyncMock()
    repo.get_job.return_value = {"status": status, "job_type": job_type, "telegram_chat_id": 1, "input": {}}
    return db, queue, repo, bot


async def iterate(fakes, sleep=None):
    db, queue, repo, bot = fakes
    await worker.run_iteration(db, repo, queue, bot, "worker", sleep or AsyncMock(), {})


@pytest.mark.parametrize("raw", ["", "test,typo"])
async def test_empty_or_invalid_allowlist_claims_nothing(allow, raw):
    allow(raw)
    fakes = worker_fakes("test")
    sleep = AsyncMock()
    await iterate(fakes, sleep)
    db, queue, repo, _ = fakes
    assert queue.mock_calls == [] and repo.mock_calls == []
    sleep.assert_awaited_once_with(worker.IDLE_DELAY)
    db.pool.execute.assert_awaited_once()  # The liveness heartbeat continues.


async def test_worker_claims_only_runnable_types(allow, monkeypatch):
    allow("test", "resolve_stories")
    fakes = worker_fakes("test")
    fakes[1].claim_allowed.return_value = []
    await iterate(fakes)
    fakes[1].claim_allowed.assert_awaited_with({"test"}, 1)
    for name in STORY_SWITCHES:
        monkeypatch.setattr(switches, name, True)
    await iterate(fakes)
    fakes[1].claim_allowed.assert_awaited_with({"test", "resolve_stories"}, 1)


@pytest.mark.parametrize("job_type", ["purge_account", "resolve_stories", "future_type"])
@pytest.mark.parametrize("status", ["queued", "running", "failed", "completed"])
async def test_blocked_job_that_still_arrives_is_left_alone(allow, job_type, status):
    """Second gate: hold even when read far past the attempt limit."""
    allow("test", "resolve_stories")
    fakes = worker_fakes(job_type, status)
    _, queue, repo, bot = fakes
    for read_ct in (1, 3, 4, 50):
        queue.claim_allowed.return_value = [{"msg_id": 1, "read_ct": read_ct, "message": {"job_id": JOB}}]
        await iterate(fakes)
    assert {c[0] for c in queue.mock_calls} == {"claim_allowed"}
    assert {c[0] for c in repo.mock_calls} == {"get_job"}
    assert bot.mock_calls == []


async def test_queue_does_not_touch_database_for_empty_list_or_unsafe_name():
    pool = Mock()
    assert await JobQueue(pool).claim_allowed(frozenset()) == []
    with pytest.raises(ValueError):
        await JobQueue(pool, 'media"; drop table jobs; --').claim_allowed({"test"})
    assert pool.mock_calls == []


# --- API --------------------------------------------------------------------

ID = str(uuid4())
GATED_ENDPOINTS = {
    "validate_profile_import": lambda: api.create_tiktok_profile_validation(
        api.TikTokProfileValidationRequest(target="@example_user"), identity=IDENTITY, idempotency_key="k"),
    "import_profile": lambda: api.confirm_profile_import(ID, identity=IDENTITY),
    "sync_profile": lambda: api.sync_profile_archive(ID, identity=IDENTITY),
    "full_sync_profile": lambda: api.full_sync_profile_archive(ID, identity=IDENTITY),
    "sync_profile_highlights": lambda: api.sync_profile_highlights(ID, identity=IDENTITY),
    "archive_profile_media": lambda: api.archive_profile_media(ID, identity=IDENTITY),
    "archive_profile_media ": lambda: api.archive_profile_post_media(ID, ID, identity=IDENTITY),
    "archive_highlight_story_media": lambda: api.archive_highlight_story_media(ID, ID, identity=IDENTITY),
    "deliver_profile_photos": lambda: api.send_archived_photos_to_telegram(ID, ID, identity=IDENTITY),
    "resolve_media": lambda: api.save_media(
        api.SaveRequest(url="https://www.instagram.com/reel/ABC123/"), identity=IDENTITY, idempotency_key="k"),
}


@pytest.fixture
def api_fakes(monkeypatch):
    fakes = {name: AsyncMock() for name in ("_repo", "_queue", "_entitlements", "_abuse")}
    for name, fake in fakes.items():
        monkeypatch.setattr(api, name, fake)
    monkeypatch.setattr(settings, "tiktok_highlights_sync_enabled", True)
    monkeypatch.setattr(settings, "tiktok_highlights_media_enabled", True)
    return SimpleNamespace(**{name[1:]: fake for name, fake in fakes.items()})


@pytest.mark.parametrize("job_type", GATED_ENDPOINTS)
async def test_api_refuses_disabled_work_before_side_effects(allow, api_fakes, job_type):
    allow(*(JOB_TYPES - {job_type.strip()}))
    with pytest.raises(HTTPException) as error:
        await GATED_ENDPOINTS[job_type]()
    assert (error.value.status_code, error.value.detail) == (503, "job_type_disabled")
    for fake in vars(api_fakes).values():
        assert fake.mock_calls == []


@pytest.mark.parametrize("job_type", GATED_ENDPOINTS)
async def test_api_accepts_the_one_allowed_type(allow, api_fakes, job_type):
    allow(job_type.strip())
    api_fakes.abuse.check.return_value = SimpleNamespace(allowed=True)
    try:
        await GATED_ENDPOINTS[job_type]()
    except HTTPException as error:
        pytest.fail(f"unexpected {error.detail}")
    except Exception:
        pass  # Response models may reject the fakes; only reaching the repository matters.
    assert any("create" in c[0] for c in api_fakes.repo.mock_calls)


async def test_deletions_are_accepted_while_cleanup_is_held(allow, api_fakes):
    allow("")
    api_fakes.repo.create_job.return_value = JOB
    assert (await api.archive_delete(ID, identity=IDENTITY))["status"] == "deletion_queued"
    assert (await api.delete_account(identity=IDENTITY))["status"] == "account_deletion_queued"
    assert [c.args[2] for c in api_fakes.repo.create_job.await_args_list] == ["purge_archive", "purge_account"]
    assert api_fakes.queue.send.await_count == 2


# --- Bot --------------------------------------------------------------------

@pytest.fixture
async def bot(monkeypatch):
    """Run the bot's real setup with fakes and capture its handlers by name."""
    handlers = {}

    class Dispatcher:
        def message(self, *_filters):
            def register(handler):
                handlers[handler.__name__] = handler
                return handler
            return register

        callback_query = pre_checkout_query = message

        async def start_polling(self, _bot):
            pass

    fakes = SimpleNamespace(handlers=handlers, **{
        name: AsyncMock() for name in ("repo", "queue", "watches", "entitlements", "abuse", "provider")})
    fakes.abuse.check.return_value = SimpleNamespace(allowed=True)
    fakes.entitlements.int_feature.return_value = (None, 5)
    fakes.entitlements.authorize_archive.return_value = SimpleNamespace(allowed=True)
    fakes.watches.count_active.return_value = 0
    fakes.provider.resolve_target.return_value = ("1", "nasa")
    fakes.repo.create_job.return_value = JOB
    for name, value in {
        "Dispatcher": Dispatcher, "init_observability": Mock(), "start_readiness_server": AsyncMock(),
        "Database": Mock(return_value=AsyncMock()), "Bot": Mock(return_value=AsyncMock()),
        "Repository": lambda _: fakes.repo, "JobQueue": lambda *_: fakes.queue,
        "WatchService": lambda _: fakes.watches, "EntitlementService": lambda _: fakes.entitlements,
        "PaymentService": Mock(), "AbuseLimiter": lambda: fakes.abuse,
        "InstagramWatchProvider": lambda *_: fakes.provider,
    }.items():
        monkeypatch.setattr(bot_main, name, value)
    await bot_main.main()

    async def send(handler, text):
        message = AsyncMock()
        message.text = text
        message.from_user = SimpleNamespace(id=7, username="u", first_name="U")
        await handlers[handler](message)
        return message.answer.await_args.args[0]

    fakes.send = send
    return fakes


BOT_COMMANDS = [
    ("stories", "/stories @nasa", {"resolve_stories"}),
    ("archive", "/archive https://www.instagram.com/reel/ABC123/", {"resolve_media"}),
    ("media_link", "https://www.instagram.com/reel/ABC123/", {"resolve_media"}),
    ("media_link", "https://www.tiktok.com/@example/video/7300000000000000000", {"tiktok_quick_save"}),
    ("watch", "/watch @nasa", {"poll_watch", "resolve_media"}),
    ("watchstories", "/watchstories @nasa", {"poll_watch", "deliver_story"}),
    ("watchboth", "/watchboth @nasa", {"poll_watch", "deliver_story", "resolve_media"}),
    ("savefriend", "/savefriend @nasa", {"poll_watch", "deliver_story"}),
]


@pytest.mark.parametrize("handler,text,needed", BOT_COMMANDS)
async def test_bot_queues_only_enabled_work(bot, allow, paid_providers_on, handler, text, needed):
    for missing in needed:
        allow(*(JOB_TYPES - {missing}))
        assert "temporarily unavailable" in await bot.send(handler, text)
    for fake in (bot.repo, bot.queue, bot.watches, bot.abuse, bot.provider):
        assert fake.mock_calls == []

    allow(*needed)
    assert "temporarily unavailable" not in await bot.send(handler, text)
    assert bot.queue.send.await_count or bot.watches.create.await_count or bot.watches.save_friend.await_count


@pytest.mark.parametrize("handler,text", [
    (h, t) for h, t, _ in BOT_COMMANDS if h in {"stories", "watchstories", "watchboth", "savefriend"}])
async def test_bot_refuses_paid_stories_by_default(bot, handler, text):
    assert "temporarily unavailable" in await bot.send(handler, text)
    for fake in (bot.repo, bot.queue, bot.watches, bot.provider):
        assert fake.mock_calls == []

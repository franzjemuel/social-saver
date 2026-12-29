"""Which job types may be queued and executed.

``ALLOWED_JOB_TYPES`` is a comma-separated list and is empty by default. One
unknown name invalidates the whole list, so a typo stops work instead of
silently running part of it. There is deliberately no wildcard.
"""
from core.config import settings
from core.paid_providers import APIFY_INSTAGRAM_STORIES, paid_provider_enabled

# Keep in step with the dispatch checks in apps/worker/main.py.
JOB_TYPES = frozenset({
    "test", "resolve_media", "tiktok_quick_save", "resolve_stories", "deliver_story",
    "poll_watch", "record_live", "finalize_live", "purge_archive", "purge_account",
    "archive_profile_media", "deliver_profile_photos", "validate_profile_import",
    "import_profile", "sync_profile", "full_sync_profile", "sync_profile_highlights",
    "archive_highlight_story_media",
})

# Job types that can do nothing without a paid request. poll_watch is mixed, so
# its processor checks the Stories part itself.
PAID_JOB_TYPES = {"resolve_stories": APIFY_INSTAGRAM_STORIES}


def parse_job_types(raw: str) -> tuple[frozenset[str], int]:
    """Return the allowed types and the number of unknown names.

    Only a count is returned for unknown names because the raw value may be a
    mispasted secret and must not reach the logs.
    """
    names = {name.strip() for name in raw.split(",") if name.strip()}
    unknown = len(names - JOB_TYPES)
    return (frozenset() if unknown else frozenset(names)), unknown


def runnable_job_types() -> frozenset[str]:
    """Allowed types, minus those whose paid provider is switched off."""
    allowed, _ = parse_job_types(settings.allowed_job_types)
    return frozenset(
        name for name in allowed
        if name not in PAID_JOB_TYPES or paid_provider_enabled(PAID_JOB_TYPES[name])
    )


def job_type_enabled(job_type: str) -> bool:
    return job_type in runnable_job_types()


def watch_part_enabled(part: str) -> bool:
    """Whether polling one part of a watch can lead to work that may run."""
    if part == "posts":
        return job_type_enabled("resolve_media")
    if part == "stories":
        return (
            job_type_enabled("deliver_story")
            and paid_provider_enabled(APIFY_INSTAGRAM_STORIES)
        )
    return False


def watch_mode_enabled(mode: str) -> bool:
    """Whether a new watch would be fully served; an active watch queues polls."""
    parts = ("posts", "stories") if mode == "both" else (mode,)
    return job_type_enabled("poll_watch") and all(map(watch_part_enabled, parts))

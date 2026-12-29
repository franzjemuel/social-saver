# Job allowlist and paid-provider switches

Everything is off by default. Enabling anything is a deliberate, per-service
environment change.

| Variable | Default | Set on |
| --- | --- | --- |
| `ALLOWED_JOB_TYPES` | empty | worker, API and bot, same value |
| `PAID_PROVIDERS_ENABLED` | `false` | worker and bot |
| `PAID_APIFY_INSTAGRAM_STORIES_ENABLED` | `false` | worker and bot |
| `PAID_APIFY_TIKTOK_HIGHLIGHTS_ENABLED` | `false` | wherever the isolated Highlights command runs |

## Job allowlist

`ALLOWED_JOB_TYPES` is a comma-separated list of names from `core/job_policy.py`.
There is no wildcard. If it is empty, or any name is unknown, no job runs. The
worker logs the runnable types and the number of unknown names at startup.

- **Worker:** `JobQueue.claim_allowed()` selects only messages for runnable jobs.
  Blocked messages are never read, so their PGMQ `read_ct` (the attempt count)
  and visibility do not change, and they do not block newer allowed jobs. A
  second check before the job is touched leaves any other blocked job alone.
- **API:** routes that create work answer `503 job_type_disabled` before any
  side effect.
- **Bot:** commands that create work, and commands that create watches, answer
  that the feature is unavailable.
- **Deletions are the exception.** Archive and account deletion requests are
  still accepted. The data is hidden at once, and the `purge_archive` or
  `purge_account` job waits until its type is allowed. Until then the stored
  files are not physically deleted.

The claim query uses the `pgmq.q_<queue>` table directly because `pgmq.read()`
cannot filter on the `jobs` table. Recheck it when PGMQ is upgraded. The worker's
database role needs `SELECT` and `UPDATE` on that table.

## Paid providers

A paid request needs the global switch and that provider's own switch. An API
token alone never enables one. Blank or misspelled values mean off. The check runs
inside the provider adapter immediately before the request. In addition:

- `resolve_stories` is not claimed while its provider is off.
- `poll_watch` skips its Stories part while the provider is off or
  `deliver_story` is not allowed. This is not counted as a watch failure. Posts
  polling continues when `resolve_media` is allowed.

`TIKTOK_HIGHLIGHTS_SYNC_ENABLED` and `TIKTOK_HIGHLIGHTS_MEDIA_ENABLED` still apply.

## Known limit

`dispatch_due_watches()` runs in the database and does not know about this list.
It still queues `poll_watch` jobs for active watches, and blocked ones accumulate.
Changing it needs a migration. Check for active watches before starting services.

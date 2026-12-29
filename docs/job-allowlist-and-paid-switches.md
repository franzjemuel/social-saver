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
cannot filter on the `jobs` table. Recheck it when PGMQ is upgraded.

### Check hosted permissions before restoring the worker

This query only reads the catalog. Find the row for the username in the worker's
`DATABASE_URL` (for a Supabase pooler username such as `postgres.<project>`, the
role is `postgres`). The first four checks must be true and both `rls_applies`
columns false. No rows at all means the queue or `jobs` table was not found.

```sql
select r.rolname as role,
       has_schema_privilege(r.oid, 'pgmq', 'USAGE') as pgmq_usage,
       has_table_privilege(r.oid, q.oid, 'SELECT') as queue_select,
       has_table_privilege(r.oid, q.oid, 'UPDATE') as queue_update,
       has_table_privilege(r.oid, j.oid, 'SELECT') as jobs_select,
       q.relrowsecurity and not (r.rolsuper or r.rolbypassrls
         or (pg_has_role(r.oid, q.relowner, 'USAGE') and not q.relforcerowsecurity)) as queue_rls_applies,
       j.relrowsecurity and not (r.rolsuper or r.rolbypassrls
         or (pg_has_role(r.oid, j.relowner, 'USAGE') and not j.relforcerowsecurity)) as jobs_rls_applies,
       (select extversion from pg_extension where extname = 'pgmq') as pgmq_version,
       current_setting('server_version') as postgres_version
from pg_roles r
cross join (select * from pg_class where oid = to_regclass('pgmq.q_media_jobs')) q
cross join (select * from pg_class where oid = to_regclass('public.jobs')) j
where r.rolcanlogin
order by r.rolname;
```

## Paid providers

A paid request needs the global switch and that provider's own switch. An API
token alone never enables one. Blank or misspelled values mean off. The check runs
inside the provider adapter immediately before the request. In addition:

- `resolve_stories` is not claimed while its provider is off.
- `poll_watch` skips its Stories part while the provider is off or
  `deliver_story` is not allowed. This is not counted as a watch failure. Posts
  polling continues when `resolve_media` is allowed.

`TIKTOK_HIGHLIGHTS_SYNC_ENABLED` and `TIKTOK_HIGHLIGHTS_MEDIA_ENABLED` still apply.

## Hard prerequisite: watch scheduler

`dispatch_due_watches()` runs in the database and does not know about this list.
It still queues `poll_watch` jobs for active watches, and blocked ones accumulate.
Changing it needs a migration.

**Do not restore the worker or the bot until that migration is merged and
applied.** The scheduler must respect disabled job types and must not queue a
second poll while one is pending.

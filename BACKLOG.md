# Backlog

## P0 launch blockers
- [ ] Keep the worker offline until the job allowlist and paid-provider switches merge, the durable attempt record and watch scheduler change below merge and are applied, the hosted queue permissions are confirmed, and restoration is separately authorized.
- [ ] Add a durable attempt record before paid calls, Telegram sends and deletions, so an ambiguous outcome is never repeated automatically (needs a migration).
- [ ] Hard prerequisite for restoring the worker: make `dispatch_due_watches()` respect disabled job types and skip watches that already have a queued poll (needs a migration).
- [ ] Before worker recovery: stop endless retries of results that can never be saved, stop `failed` jobs from rerunning on redelivery, stop jobs from being failed without ever running, and add startup backoff.
- [ ] Review and staging-test PR #37: real persistent Telegram chat buttons, contextual inline Web App launch buttons, correct published archive/Add Profile destinations, and unchanged TikTok Quick Save.
- [ ] Design tenant-scoped personal /status separate from admin-only global system health and durable notification outbox.
- [ ] Build Instagram/TikTok universal one-paste intent router with explicit media/profile/story actions and capability gates.
- [ ] Diagnose portrait vs square TikTok native Telegram quick-save playback: compare ffprobe MP4 geometry, short file fingerprints, and Telegram receipt dimensions with one controlled direct/short link pair after reviewed staging release.
- [x] Validate real TikTok app short-share URL -> worker redirect -> native forwardable Telegram MP4 in staging (tester confirmed 2026-10-12).
- [x] Create persistent GitHub repository (`franzjemuel/social-saver`).
- [ ] Provision staging Telegram bot/token.
- [ ] Provision Postgres/Supabase + PGMQ.
- [ ] Provision private R2 + least-privilege API/worker credentials.
- [ ] Provision Railway bot/API/worker. Config-as-code is ready in v3.7; external project/service creation remains.
- [ ] Apply migrations and pass staging canary.
- [ ] Complete real Reel -> queue -> worker -> Telegram test.
- [x] Configure worker-only Apify token and complete `/stories` -> worker -> Telegram acceptance test.
- [ ] Deploy and prove Apify-backed `/watchstories` automatic delivery for one new Story.
- [ ] Configure the requested staging Telegram account in `ADMIN_TELEGRAM_USER_IDS` and verify `/plan` reports Admin.
- [ ] Complete archive-on-save -> R2 -> authorized download test.
- [ ] Complete two-account tenant-isolation acceptance test.

## P1 private beta
- [ ] Mini App job progress UI.
- [ ] Archive UI and Saved Friends management UI.
- [x] Add tenant-scoped profile archive read API for future private frontend rendering.
- [x] Archive deletion and physical cleanup boundary.
- [x] Full account deletion pipeline.
- [ ] Finalize backup/log/payment retention periods and deletion UX copy.
- [ ] Privacy policy and terms.
- [ ] Measure costs and tune quotas/pricing.
- [ ] Operational alerts for queue lag, heartbeat, provider session and delivery failures.

## P2 hardening
- [ ] Recorder network egress isolation and real Live staging proof.
- [ ] Credential/session rotation runbook.
- [ ] Database backup/restore drill.
- [ ] Abuse/takedown/support workflow.

## P3 expansion
- [x] Add provider-neutral private profile archive schema, bounded async-safe tt-dlp TikTok profile scanner, and yt-dlp per-post metadata normalizer (v3.9 foundation).
- [x] Add worker-owned, SHA-256-deduplicated private R2 persistence and authorized playback for profile archive videos, with real-Postgres UUID queue binding coverage and native no-cookie yt-dlp concrete-post acquisition.
- [x] Complete the one-video TikTok profile-media persistence/playback/idempotency acceptance using `docs/profile-archive-media-canary.md`; one of 12 benchmark posts now has private persisted video and the other 11 remain intentionally unprocessed.
- [x] Preserve ordered TikTok photo/carousel candidate metadata and provider-neutral `photo` asset rows during import and sync; no image bytes are downloaded or exposed to browsers.
- [x] Extend the worker-owned profile-media path to validate, persist, deduplicate, and privately store bounded TikTok photo/carousel assets; preserve partial carousel progress and do not alter video behavior. Attached positions remain preservation-first on upstream reorders.
- [ ] Review and deploy the sanitized TikTok image HTTP-framing diagnostics and
  non-critical duplicate-header correction before the next bounded hosted photo
  retry; retain strict framing and generic customer-facing errors.
- [ ] Run one bounded hosted photo/carousel persistence and private per-position playback acceptance, then add frontend image/carousel rendering without exposing candidate or storage URLs.
- [ ] Add a durable private-object reconciliation workflow for uploads that complete
  before their `stored_objects` record can commit; it must prove no durable reference
  before deletion.
- [x] Reuse the bounded profile-media worker path to back up all eligible imported TikTok videos while skipping already persisted assets.
- [x] Add tenant-authorized attachment download links for already archived profile videos; frontend Save control remains pending.
- [x] Add tenant-authorized Telegram prepared-message creation for an already archived TikTok MP4; frontend native-share control and hosted Telegram acceptance remain pending.
- [x] Add tenant-authenticated TikTok profile-target validation jobs and safe status previews for the future Add Profile flow.
- [x] Add profile-import confirmation and bounded worker-owned TikTok metadata import after validation; do not imply full media persistence.
- [x] Add manual worker-owned TikTok profile metadata sync with full-ID presence reconciliation and bounded enrichment; frontend Sync control remains pending.
- [ ] Review the synthetic-only, tenant-scoped TikTok Profile Highlights manual-sync candidate. A separately approved live-provider phase must add licensing, spend budgets, durable per-Actor invocation receipts, and safe metadata read projections before enabling the feature gate.
- [ ] Review the Highlight provider invocation-ledger foundation and connect it
  only to an approved asynchronous provider run/receipt flow; keep live Actor
  registration disabled until licensing and staged-spend approval.
- [ ] Review the synthetic-only Highlight descriptor-to-archive bridge. Before
  enabling it, approve provider licensing, a server-owned invocation policy,
  migration 025/026 rollout, and one bounded paid one-Story staging test; do
  not place descriptors, provider tokens, or raw responses in jobs or storage.
- [ ] Review the synthetic-only Highlight Story media archive foundation. Keep
  live descriptor resolution disabled pending provider licensing, reviewed
  durable invocation accounting, and a one-Story staging approval. The
  hardened MP4 descriptor transport is separately test-covered but has no live
  provider registration or hosted acceptance.
- [ ] Build Add Profile UI (input, preview/confirm, and progress) in the frontend; existing archive browse/detail and playback remain separate.
- [ ] Add frontend video-backup/progress controls and later bounded resumable larger-history batches. See `docs/profile-archive-media-next-steps.md` for photo/carousel, rescan/removal, and historical-engagement design.
- [ ] Add a Mini App control that calls the prepared-message endpoint and then Telegram's native `shareMessage`, followed by one bounded hosted sharing acceptance.
- [ ] Review and, if approved, ship worker-owned owner-DM delivery for one complete
  archived TikTok photo set (1–10 JPEG/PNG positions) using `sendPhoto` or
  `sendMediaGroup`; perform one bounded hosted acceptance without provider reacquisition.
- [ ] Add direct Save Photo via a short-lived tenant-authorized attachment download,
  preferring Telegram Mini App `downloadFile` where supported and a non-persistent
  browser fallback otherwise.
- [ ] Add ordered Save Carousel ZIP creation in a worker, with a short-lived
  tenant-authorized download and no browser-side mass signing.
- [ ] Design explicit >10 carousel batching, original-quality document delivery,
  durable bot-chat authorization, delivery receipts/idempotency, and optional
  future cross-chat sharing before expanding owner-DM photo delivery.
- [ ] Facebook provider adapter after Instagram launch gate.
- [ ] Facebook Stories through existing watch/archive contracts.

- [x] Enforce worker-only physical archive deletion from both Mini App and Telegram bot (v3.6).

- [x] Add GitHub-to-Railway config-as-code and build all three service images in CI (v3.7).

- [x] Enforce per-service least-privilege secret boundaries with a strict deployment gate (v3.8).

## Takeover findings (2026-09-28)

- [x] Repair package discovery that blocked every pip/container build.
- [x] Replace stale auth function-name assertion with actual route dependency checks.
- [x] Consolidate CI and add installed-wheel/container import verification.
- [x] Implement isolated staging canary and probe cleanup on a review branch.
- [ ] Merge canary isolation after review and validate against hosted PGMQ/R2.
- [ ] Verify/fix Postgres JSON codecs with real database round-trip tests.
- [ ] Confirm hosted staging identifiers and secrets via hosting secret stores.
- [ ] Pin a tested dependency resolution for repeatable staging releases.

- [x] Publish repository with user authorization and enable enforced main-branch protection.

## Issue #3 execution

- [x] Implement per-connection JSON codecs and serialized-canary compatibility.
- [x] Add a real disposable Postgres/PGMQ/worker integration gate to CI.
- [x] Apply user-approved migration 011 correction: replace two constraint-index
  drops with ALTER TABLE DROP CONSTRAINT. Local verification passed; actual
  database replay still requires a passing integration run.
- [ ] Pass the real integration gate (run 36576459256 failed at migration 011),
  prove the queue/worker round trip, and review stacked PR #4 after PR #2.
- [ ] Complete hosted service provisioning and the authorized Reel acceptance test.

## Hosted Reel follow-up — 2026-09-30

- [x] Verify hosted migrations, PGMQ and actual worker heartbeat after Dockerfile fix.
- [x] Diagnose public Reel ClientGraphqlError from first hosted job.
- [x] Implement/test authenticated Reel fallback with session stop/cooldown guards.
- [ ] Pass fallback CI, review/release to staging, verify account session and retry
  one authorized Reel. Telegram media delivery remains unproven.


## Full profile archive follow-up — 2026-10-06

- Backend full-history TikTok indexing/enrichment is implemented on the review branch.
- Frontend still needs an explicit Full Sync/Complete Profile control plus progressive
  pagination through `GET /v1/profile-archives/{profile_id}/posts`.
- Full Sync remains metadata-only; automatic full-account MP4 backup is intentionally
  separate from this increment.

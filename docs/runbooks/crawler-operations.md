# Crawler operations

## Safety boundary

PostgreSQL is authoritative. Google Sheets is staging transport. The existing ChatGPT task is
independent and is not changed by this crawler.

## Daily execution

Run migrations, discover due public feeds, recover abandoned leases, crawl the due ATS queue,
verify the plausible India subset, then sync/export the completed run.
Never sync a `RUNNING` crawl. `career-crawler daily-run --discover-sources` performs the complete
local workflow. A `PARTIAL` crawl still verifies, exports, and notifies positive observations;
failed or incomplete boards remain excluded from disappearance and closure reconciliation. Its
CSV writes are atomic and named with the crawl-run ID prefix. Use `career-crawler postprocess-run
<crawl-run-id>` to replay interrupted post-processing without recrawling. The installed systemd
timer enqueues this workflow shortly after boot and every 30 minutes while the system is on. Each
automatic operation drains the entire currently due verified-board queue with bounded concurrency;
`--max-companies 0` is the unlimited sentinel, and successfully scanned boards become due again
after 30 minutes. This
throughput target is for a large accumulated job corpus, including million-plus observations over
time; it is not a claim that public ATS directories contain a million distinct verified companies.

## Personal production operation

`./ops/install-services.sh` starts PostgreSQL, installs the private web service, worker, and
crawler timer, and enables them. The crawler starts shortly after boot and repeats every 30
 minutes. Before each queued run, the service applies the controlled company-universe import
 idempotently, so the initial ATS seed is automatically present after migrations. Open
 `http://127.0.0.1:8090/ui`; use `/ui/runs` for execution evidence and
`/ui/shortlist` for current verified results.

Inspect the automatic schedule and run evidence:

```bash
systemctl list-timers career-crawler.timer
systemctl status career-crawler.timer
journalctl -u career-crawler.service --since today --no-pager
```

Each unattended run should finish with one JSON summary containing `status: COMPLETED` or
`status: PARTIAL`, verification counts, notification status, and both export paths. A `PARTIAL`
crawl still requires investigation even though its positive jobs are processed; do not treat
stale CSVs as the current run. Release readiness still requires three
successful unattended trials before calling the schedule production-ready:

```bash
systemctl status career-crawler.service
```

Successful runs report Telegram and optional email delivery status. Telegram is the primary mobile
channel: set `JOB_INTELLIGENCE_TELEGRAM_ENABLED`, `JOB_INTELLIGENCE_TELEGRAM_BOT_TOKEN`, and
`JOB_INTELLIGENCE_TELEGRAM_CHAT_ID` in the service environment. Create the bot with `@BotFather`,
send it `/start`, set the token, and run `career-crawler telegram-chats` to list private chat IDs
without exposing the token. Each message contains an official direct-application button. All
unsent eligible jobs are delivered without a quantity cap, paced at roughly one message per second
for Telegram's single-chat limit. Server-provided `retry_after` cooldowns are honored and
successful jobs are deduplicated.

Email is disabled by default. To use it as a fallback, set `JOB_INTELLIGENCE_EMAIL_ENABLED`,
`JOB_INTELLIGENCE_EMAIL_TO`, `JOB_INTELLIGENCE_EMAIL_FROM`, `JOB_INTELLIGENCE_SMTP_HOST`,
`JOB_INTELLIGENCE_SMTP_PORT`, `JOB_INTELLIGENCE_SMTP_USERNAME`, and
`JOB_INTELLIGENCE_SMTP_PASSWORD`. Delivery is recorded by job, channel, and recipient, so
successful notifications are not repeated. Configuration failures are reported as
`SKIPPED_NOT_CONFIGURED`; notification links do not submit applications automatically.

The timer runs shortly after boot and every 30 minutes while the system is on. Disable it with
`sudo systemctl disable --now career-crawler.timer`.

### Public discovery feeds

`career-crawler discover-public-feeds` and automatic runs use 18 public machine-readable endpoints
for remote and relocation-oriented leads: Remote OK JSON, the official We Work Remotely category
RSS feeds, official Remotive category RSS feeds, Himalayas JSON, Jobicy JSON, and the Arbeitnow
remote API. Each endpoint is persisted as its own scan with source and attribution URLs. Feeds are
throttled independently; the 30-minute timer processes due sources without polling cached or
rate-limited providers too often. When a record contains an exact public Greenhouse, Lever, Ashby,
or SmartRecruiters application URL, the crawler validates the tenant through its public ATS API
and queues the board with `PUBLIC_ATS_API` provenance. Non-ATS feed URLs remain discovery evidence
only and require official-page verification before application tracking. Each run also backfills
unpromoted candidates already in PostgreSQL, so a feed throttle does not prevent previously
harvested official ATS links from expanding the queue.

When feed candidates do not expose enough official ATS links, the same workflow uses the public
Internet Archive [CDX directory](https://github.com/internetarchive/wayback/blob/master/wayback-cdx-server/README.md) and [Common Crawl CDXJ index](https://commoncrawl.org/cdxj-index/) as broad candidate sources for Greenhouse, Lever, Ashby, SmartRecruiters, and Workday. It extracts only exact ATS-host tenants, uses the three newest Common Crawl indexes, and probes a rotating batch of up to 2,000 tenants per provider per hour against the current public ATS API. That is a maximum of 10,000 live tenant probes per hourly discovery window when all five provider pools are populated. The archive indexes are therefore discovery sources, not verification evidence; stale, empty, redirected, malformed, unavailable, or nontechnical boards are rejected and are not presented as target companies. A board must expose at least one live broad technical role, including developer and adjacent engineering titles; location and the narrower backend/India shortlist are evaluated later. ATS probes run concurrently within a strict per-host rate limiter. The scan metadata records each index, candidate count, batch offset, checked count, empty rejection count, nontechnical rejection count, and verified count for auditability.

### Durable UI operations

The admin UI does not execute crawls inside the web process. `Start complete run` inserts one
`operation_jobs` row and returns immediately. A PostgreSQL partial unique index permits only one
queued/running daily operation, so retries and double-clicks reuse the active request. The
`job-intelligence-worker.timer` polls every 30 seconds and the worker claims rows with
`FOR UPDATE SKIP LOCKED`.

Inspect both the UI `/ui/runs` operation table and the service journal:

```bash
systemctl status job-intelligence-worker.timer
systemctl status job-intelligence-worker.service
journalctl -u job-intelligence-worker.service --since today --no-pager
```

A worker process that remains `RUNNING` for more than two hours is failed as `Worker lease
expired` before the next row is claimed. The underlying crawler recovery retains page cursors and
releases expired crawler leases. Do not manually turn failed operation rows into successes.

Failure probes:

1. Queue a run, stop the web service, and confirm the worker still processes it.
2. Stop the worker timer, queue twice, and confirm only one `QUEUED` row exists.
3. Restart the timer and confirm the row reaches `SUCCEEDED` or retains a specific failure.
4. Kill a worker during a crawl; after the stale threshold, confirm the operation fails and crawler
   recovery safely resumes source work without treating a partial board as closure evidence.

## Health checks

1. `docker compose ps` must show PostgreSQL healthy.
2. `alembic current` must equal `alembic heads`.
3. The latest `crawl_runs` row must have `finished_at`, exact metrics, and `COMPLETED` or explained `PARTIAL` status.
4. Every completed attempt must have a released queue lease.
5. `raw_occurrences` must equal stored observations for that run.
6. A partial/failed attempt must not create disappearance or closure events.
7. `requests` must equal the number of recorded request latency samples; `latency_ms_total >= latency_ms_max >= p99 >= p95 >= p50` for non-empty runs.

Useful safe checks are `docker compose ps`, `alembic current`, `alembic heads`, and read-only SQL counts grouped by run/status. Never repair identity, closure, or ownership with ad-hoc updates; capture conflicting IDs and use an application-level repair with tests.

API `/health` requires the bearer token. `401` means token configuration, not database health. A `409` from lookup/upsert indicates ambiguous identity; compare company, provider, exact requisition ID, raw URL, and normalized URL. Diagnose a missing expected snapshot by comparing its SHA-256 content hash with the latest stored hash before retrying.

## Recovery

`career-crawler recover --older-than-minutes 30` marks abandoned runs/attempts failed and safely returns expired leases to retry. Cursor state is retained. Do not manually mark missing jobs closed.

## Backup and restore test

Run `ops/backup.sh`, then `ops/restore-test.sh /absolute/path/to/job-intelligence-<timestamp>.dump`. The restore test validates the archive, restores into a uniquely named temporary database, compares authoritative table counts, and drops only that temporary database on exit. Never restore over the production database as a test.

Measured 2026-08-27 recovery: `job-intelligence-20260827T151206Z.dump` restored successfully. Counts matched for companies (9), jobs (5,185), raw observations (5,466), crawl runs (2), crawl attempts (13), verification attempts (104), and company discovery sources (8). The temporary restore database was removed automatically.

## Company-universe imports

Use `career-crawler import-company-universe companies.csv`. Every row must provide `company_key`, `company`, `ats_provider`, `ats_tenant`, `provenance_url`, `verification_method`, and timezone-aware `verified_at_utc`. Optional fields are `canonical_careers_url` and `priority`. The import is atomic and idempotent, rejects HTTP or missing provenance, and refuses to replace an existing queue item with a conflicting provider or tenant. Do not derive or guess ATS tenants merely to enlarge the seed.

An `(ats_provider, ats_tenant)` identity can belong to only one company. Conflicts fail rather than splitting one official board across multiple canonical companies.

## Staging replay

Google export reads existing `scan_id` and `(scan_id, job_key)` values before appending. Replaying a completed run skips existing rows. Unfinished runs are rejected. PostgreSQL remains authoritative if the Sheets API fails between the read and append operations; rerun the same export after resolving the failure.

## Incident classifications

- 429: `RATE_LIMITED`, delayed retry, no closure evidence.
- Timeout/5xx: `RETRYABLE_SOURCE_FAILURE`, cursor retained, no closure evidence.
- Parse/schema change: `SOURCE_OR_PARSE_FAILURE`; capture a redacted fixture before adapter repair.
- Redirect to homepage, JavaScript wall, CAPTCHA: `TECHNICALLY_UNVERIFIABLE`, not closed.
- 404/410 on exact official requisition: terminal verification evidence, but retain historical observations.

## Secrets

Keep database passwords, API tokens, and Google OAuth access material only in `.env` or the service manager. Logs and fixtures must not contain bearer tokens or candidate personal data.

Before a client or production handoff, run `ops/validate-production-config.sh`. It checks `.env`
mode, rejects development placeholders, requires sufficiently long database/API/session secrets,
prevents the test database from being selected as production, and requires secure cookies for a
non-loopback bind. Rotate the operational PostgreSQL role and `.env` value together; do not edit
only one side of that credential pair.

On suspected exposure, stop remote access, rotate the affected database/API/session/OAuth secret, restart the service, revoke browser sessions by changing the session secret or account session version, and inspect redacted logs and audit events. Logs are emitted to the process supervisor as JSON; configure retention there. Redact authorization headers, cookies, passwords, OAuth material, application notes, and personal contact data before sharing an incident artifact.

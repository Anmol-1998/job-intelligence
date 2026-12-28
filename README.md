# Job Intelligence

Local, authenticated PostgreSQL-backed source of truth for job discovery and application history.

Start with the [documentation index](docs/README.md). It links the API/automation guide, private web-client guide, engineering reference, operations runbook, and compact AI-agent entry path.

**Working on the code?** Start with [find your way](docs/FIND-YOUR-WAY.md), and use [find out what went wrong](docs/DEBUGGING.md) when something breaks. AI coding tools read [AGENTS.md](AGENTS.md).

## Local setup

```bash
cp .env.example .env
# Replace all placeholder secrets. Keep POSTGRES_PASSWORD and the password in DATABASE_URL identical.
docker compose up -d postgres
python3 -m venv .venv
.venv/bin/pip install -e '.[test]'
.venv/bin/alembic upgrade head
.venv/bin/python -m job_intelligence
```

If the system Python lacks `venv`, dependencies can instead be installed into a local `.deps` directory and commands run with `PYTHONPATH=.deps`.

Integration tests use the isolated `postgres-test` service on loopback port 54330. They must never point at the operational database on port 54329 because the fixture truncates test tables:

```bash
docker compose up -d postgres-test
JOB_INTELLIGENCE_DATABASE_URL=postgresql+psycopg://job_intelligence:test-local-only@127.0.0.1:54330/job_intelligence_test \
  .venv/bin/alembic upgrade head
.venv/bin/pytest -q
```

Python 3.12 or newer and Docker Compose are required. A successful release check is: all collected tests pass, `alembic check` reports no new upgrade operations, `python3 -m compileall -q job_intelligence migrations tests` succeeds, `systemd-analyze verify ops/systemd/*.service ops/systemd/*.timer` succeeds, and `git diff --check` is silent. Run the complete automated gate with `./ops/release-check.sh`; it uses only the isolated PostgreSQL service on port 54330 for tests and never the operational database.

The application binds to `127.0.0.1:8090` by default. API endpoints, including health, require:

```text
Authorization: Bearer <JOB_INTELLIGENCE_API_TOKEN>
```

The Compose port and API bind to loopback only. Do not expose the HTTP development server remotely. Use HTTPS termination and independently managed secrets before any remote access.

## Private web client

Set a strong `JOB_INTELLIGENCE_UI_SESSION_SECRET`, migrate the database, and provision the first administrator without putting its password in shell history:

```bash
career-crawler create-user admin@example.com "Workspace Admin" --role ADMIN
```

Start the application and open `http://127.0.0.1:8090/ui`. The responsive server-rendered Bootstrap workspace uses expiring secure sessions, CSRF protection, login lockout, admin/user authorization, forced temporary-password replacement, and per-user isolation for reviews, applications, timelines, and resume variants. Administrators additionally control crawler operations, companies, exports, and user access. API routes retain separate bearer-token authentication. See [`docs/clients/private-web-ui.md`](docs/clients/private-web-ui.md).

## Identity rules

- Canonical jobs are matched by company + ATS provider + exact requisition ID, then canonical URL.
- If those identifiers point to different rows, the request fails with `409`; records are never merged automatically.
- Pre-verification URLs live in `discovered_candidates` and can be promoted to an exact job.
- Tracking query parameters beginning with `utm_` and URL fragments are removed during URL normalization.
- Unchanged `(job_id, content_hash)` snapshots are not duplicated.

## Phase 1 endpoints

- `POST /api/v1/scan-runs`
- `PATCH /api/v1/scan-runs/{id}`
- `POST /api/v1/scan-runs/{id}/results`
- `GET /api/v1/jobs/lookup`
- `POST /api/v1/jobs/upsert`
- `GET /api/v1/context/job-scan`
- `POST /api/v1/applications`
- `POST /api/v1/applications/{id}/events`

## ATS crawler

The crawler currently supports structured public Greenhouse, Lever, Ashby, Workday, SmartRecruiters, and configured public SuccessFactors OData boards. Broad lead discovery consumes 18 permitted public machine-readable endpoints across Remote OK, We Work Remotely, Remotive, Himalayas, Jobicy, and Arbeitnow. It also uses the public [Internet Archive CDX index](https://github.com/internetarchive/wayback/blob/master/wayback-cdx-server/README.md) and [Common Crawl index](https://commoncrawl.org/cdxj-index/) as candidate directories for historically observed Greenhouse, Lever, Ashby, SmartRecruiters, and Workday board URLs, then live-validates each tenant through the ATS API before queueing it. A new board is admitted only when its live postings include a broad technical title such as software/developer, backend, platform, cloud, data, security, QA automation, SRE, DevOps, mobile, or another related engineering role; merely being a company or having an archived URL is insufficient. The directory is processed in rotating batches of up to 2,000 boards per provider per hour, with the three newest Common Crawl indexes, parallel probing, and source-specific rate limits, so it can expand well beyond the controlled seed without guessing ATS tenants. When a lead exposes an exact supported ATS application URL, the crawler applies the same technical-title gate, validates that ATS tenant, and adds the company board to the authoritative queue with provenance; all other leads remain candidates until verified against an official application page. PostgreSQL is authoritative; CSV and optional Google Sheets API synchronization are staging transports compatible with the existing workbook.

```bash
.venv/bin/alembic upgrade head
.venv/bin/career-crawler seed-company "DoorDash India" greenhouse doordashindia \
  --careers-url https://job-boards.greenhouse.io/doordashindia
.venv/bin/career-crawler crawl --max-companies 0 --concurrency 12
.venv/bin/career-crawler export-scan-results <crawl-run-uuid> ./exports/scan-results.csv
.venv/bin/career-crawler verify-run <crawl-run-uuid>
.venv/bin/career-crawler export-verified-shortlist <crawl-run-uuid> ./exports/verified-shortlist.csv
.venv/bin/career-crawler import-company-universe ./companies.csv
.venv/bin/career-crawler discover-public-feeds
```

Completed runs can push newly observed, exact-verified technical roles to a private Telegram chat,
including an `Apply on official site` button. Create a bot with Telegram's `@BotFather`, send that
bot `/start`, then store its token in `.env` (never commit it):

```text
JOB_INTELLIGENCE_TELEGRAM_ENABLED=true
JOB_INTELLIGENCE_TELEGRAM_BOT_TOKEN=<BotFather token>
JOB_INTELLIGENCE_TELEGRAM_CHAT_ID=<private numeric chat ID>
```

After setting only the token, discover the private chat ID without printing the token:

```bash
.venv/bin/career-crawler telegram-chats
```

After copying the selected `chat_id` into `.env`, verify delivery immediately:

```bash
.venv/bin/career-crawler telegram-test
```

Telegram is the primary channel. The crawler sends every unsent verified job, paced at roughly one
message per second to respect Telegram's single-chat limit, and records successful deliveries in
PostgreSQL so the same job is not pushed repeatedly. Telegram `429` responses use the server's
`retry_after` cooldown and failed deliveries remain retryable. Email is an optional
disabled-by-default fallback. To enable it for `you@example.com`, configure Gmail
SMTP with a dedicated app password:

```text
JOB_INTELLIGENCE_EMAIL_ENABLED=true
JOB_INTELLIGENCE_EMAIL_TO=you@example.com
JOB_INTELLIGENCE_EMAIL_FROM=you@example.com
JOB_INTELLIGENCE_SMTP_HOST=smtp.gmail.com
JOB_INTELLIGENCE_SMTP_PORT=587
JOB_INTELLIGENCE_SMTP_USERNAME=you@example.com
JOB_INTELLIGENCE_SMTP_PASSWORD=<Gmail app password>
```

Missing Telegram or SMTP credentials produce `SKIPPED_NOT_CONFIGURED` in the run summary; they do
not silently claim that a notification was sent. Notifications contain official application links
and do not submit applications automatically.

For the normal complete workflow, use one command. It recovers abandoned work, crawls due
companies, verifies plausible jobs, and atomically writes both run-specific exports. A partial
crawl still verifies, exports, and notifies positive observations from pages that were fetched;
failed boards never supply closure evidence. Add `--discover-sources` when running manually if
company-site and configured Google discovery should be included:

```bash
.venv/bin/career-crawler daily-run --discover-sources
```

If post-processing was interrupted for an earlier completed or partial crawl, replay it without
recrawling companies. Verification and Telegram delivery remain deduplicated:

```bash
.venv/bin/career-crawler postprocess-run <crawl-run-id>
```

Results are available at `http://127.0.0.1:8090/ui`, especially `/ui/runs` and
`/ui/shortlist`. To install the private web service, worker, and automatic crawler timer:

```bash
./ops/install-services.sh
```

The installed crawler timer starts shortly after boot and runs every 30 minutes while the system
is on. It enqueues at most one active complete run and drains every currently due verified board;
the worker timer polls every 30 seconds and processes the queue with bounded concurrency and
provider rate limits. Successfully scanned boards become due again after 30 minutes. Zero is the
CLI sentinel for an unlimited company count. This is sized for a large accumulated job corpus, including a million-plus
observations over time, not a claim that a million distinct companies can be verified from
public ATS directories. The crawler service also imports the controlled company-universe CSV idempotently
before enqueueing, so the initial seed is not a separate manual step. Each automatic complete run refreshes due official ATS boards, invokes the public feed discovery layer, and advances the rotating public ATS directory discovery when its one-hour provider window is due. Feed providers are throttled individually according to their published limits, so a 30-minute scheduler does not mean every provider is polled every 30 minutes. A board is counted as verified only after its current public ATS API returns live jobs; archive records alone never enter the authoritative queue.
UI-triggered complete runs are also persisted in PostgreSQL, so closing or restarting the browser/web
process does not discard queued work. `/ui/runs` shows queued, running, successful, and failed
operation evidence.

After installation, inspect several unattended runs with `systemctl list-timers career-crawler.timer`
and `journalctl -u career-crawler.service --since today --no-pager`. Release readiness still
requires successful unattended trials and the database/browser validation gates in
`docs/runbooks/release-readiness.md`.

The verified shortlist contains only jobs whose latest exact-page attempt passed the requisition, title, application availability, and India eligibility gates. Google staging export rejects unfinished runs and skips run/result keys already present, so replay does not append duplicates.

[`data/company-universe-controlled-20260827.csv`](data/company-universe-controlled-20260827.csv) is the controlled multi-ATS seed proven from public ATS APIs or exact official ATS career pages on 2026-08-27. It is intentionally not described as a comprehensive company universe. Runtime discovery can expand PostgreSQL beyond this seed through live-validated ATS directory candidates and exact ATS links from public feeds; never guess ATS tenants.

Queue workers use PostgreSQL row locks with `SKIP LOCKED`, expiring leases, and a cursor checkpoint after each successfully ingested page. One requisition observation, canonical update, changed snapshot, and state event commit atomically. A partial or failed board never supplies closure evidence. A missing job becomes `DISAPPEARED` after one authoritative complete scan and `CLOSED` only after a second consecutive complete absence.

The CLI and systemd timer do not modify the existing ChatGPT task. The crawler timer is now
enabled by the installer and runs every 30 minutes; disable it with
`sudo systemctl disable --now career-crawler.timer` if needed.

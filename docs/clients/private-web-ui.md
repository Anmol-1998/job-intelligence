# Private web client

## Purpose

The server-rendered Bootstrap client is the human operations surface for the local crawler. It reads and writes the same PostgreSQL source of truth as the API and CLI. It does not create parallel browser storage or spreadsheet state.

Open `http://127.0.0.1:8090/ui` after starting the FastAPI application. The root URL redirects there. UI access requires an active account and uses an expiring HttpOnly, SameSite session cookie plus CSRF protection on every state-changing form. API routes retain separate bearer-token protection.

Normal users can browse shared verified market evidence and privately manage their own reviews, applications, timelines, outcomes, and resume variants. Administrators can additionally operate crawls and verification, retry queue items, inspect companies and runs, export evidence, and provision or disable accounts. Cross-user personal records return `404` to avoid disclosing their existence.

Set `JOB_INTELLIGENCE_UI_COOKIE_SECURE=true` whenever TLS terminates at the application-facing origin. Provision accounts with `career-crawler create-user`; omitting `--password` uses a non-echoing prompt. CLI-created passwords are treated as user-selected and do not require an immediate replacement. Use `career-crawler accept-current-password <email>` to clear the legacy forced-change flag for an existing account whose password was selected by its owner. Never share an account between people.

After the first upgrade from the former single-user workspace, deliberately assign any pre-authentication reviews, applications, and resume variants with `career-crawler claim-legacy-data owner@example.com`. The migration leaves them unowned so it cannot silently expose personal records to the wrong new account.

## Supported workflow

1. Review current totals, latest run, and failures on `/ui`.
2. Start a bounded crawl from the overview or `/ui/runs`.
3. Inspect run metrics, company attempts, and exact run-scoped verification evidence at `/ui/runs/{run_id}`.
4. Trigger exact verification only after the crawl finishes.
5. Review `/ui/review`; record separate engineering, stack, transition, quality, and interview-probability scores with an explicit decision and priority.
6. Classify every gap as `blocker:`, `significant:`, `learnable:`, or `minor:`. Capture matching evidence, ATS risks, rationale, and a dated next action.
7. Use `/ui/shortlist`, or download all observations or the verified shortlist as CSV.
8. Inspect due, scanned, blocked, and leased companies at `/ui/queue`. Retry only a non-active or expired item; its cursor is retained.
9. Search canonical jobs by title, company, location, requisition, status, or ATS provider.
10. Register resume variants, then record the exact variant used for each application.
11. Track application progression and dated events under `/ui/applications`; review aggregate outcomes under `/ui/analytics`.

## Control and retry behavior

- Crawl starts are bounded to 1–100 companies. Queue claims remain protected by PostgreSQL leases and `SKIP LOCKED`.
- A retry returns a queue item to `PENDING` without erasing its cursor or history. A currently active lease returns `409` rather than being stolen.
- Verification of a running crawl returns `409`. New verification attempts are append-only and carry the originating crawl-run ID.
- Background work uses the same recovery rules as the CLI. If the process stops, run `career-crawler recover --older-than-minutes 30` before retrying.
- CSV downloads are generated from PostgreSQL at request time. The shortlist includes only jobs whose latest attempt passes exact requisition and application gates and whose deterministic title/location triage is plausible.

## Pages

| Page | Purpose |
|---|---|
| `/ui` | Health summary, latest run, recent failures, start crawl |
| `/ui/runs` | Run history and latency/request metrics |
| `/ui/runs/{id}` | Attempts, company counts, run-scoped verification, exports |
| `/ui/queue` | ATS tenants, due state, leases, safe retry |
| `/ui/jobs` | Paginated canonical job search and filters |
| `/ui/jobs/{id}` | Job evidence, state history, application form |
| `/ui/review` | Structured opportunity assessment and decisions |
| `/ui/shortlist` | Current verified target shortlist |
| `/ui/applications` | Application status tracking |
| `/ui/applications/{id}` | Application event timeline |
| `/ui/analytics` | Decision, application, ATS, and source outcomes |
| `/ui/companies` | Company provenance and crawler coverage |
| `/ui/resumes` | Resume positioning variants |

## Errors and diagnosis

- `404`: the requested run, job, queue item, or application no longer exists.
- `409`: an active queue lease was protected, or verification was requested before a run finished.
- Empty shortlist: run exact verification, then inspect failure classes on job detail pages.
- Run metrics do not match observations: inspect the run’s company attempts and follow `docs/runbooks/crawler-operations.md` before retrying.
- Styling and Bootstrap interactions are served locally; the client does not depend on a public CDN.

## Compatibility and verification

The client requires a modern browser and JavaScript only for Bootstrap navigation/dismiss controls; all forms and data pages work with ordinary HTML requests. Integration coverage lives in `tests/test_ui.py`. Run the complete isolated suite before release.

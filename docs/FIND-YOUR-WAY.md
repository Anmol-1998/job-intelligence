# Find your way around the code

Read this once, with the code open next to it. It takes about 20 minutes. When something is broken, go to [DEBUGGING.md](DEBUGGING.md).

## The whole system in six lines

1. **Two front doors.** `job_intelligence/main.py` has the API and starts the web app. `job_intelligence/crawler/cli.py` has every `career-crawler` command. **Start every search in one of these two.**
2. The web pages are in `job_intelligence/ui.py`, with their HTML in `job_intelligence/templates/`.
3. `job_intelligence/crawler/` visits official job boards. There is one adapter for each kind of board in `job_intelligence/crawler/adapters/`.
4. `job_intelligence/models.py` has every table. `migrations/` has every change to them.
5. `job_intelligence/config.py` has every setting. Each one is `JOB_INTELLIGENCE_…` in `.env`.
6. PostgreSQL is the only truth. Files and messages are copies of it.

## Follow one job, from a board to a message

This is what `career-crawler daily-run` does. Open each file as you read.

| Step | Where | What to notice |
|---|---|---|
| 1. The command starts | `daily_run()` in `cli.py` | It lists all the other steps, in order |
| 2. A company is taken from the queue | `claim_next()` in `queue.py` | `SKIP LOCKED`: two workers never take the same company |
| 3. Its board is read, page by page | `CrawlRunner` in `runner.py`, `fetch_page()` in an adapter | The place reached is saved after each page, so a crash can carry on |
| 4. Each job is saved | `ingest_observation()` in `ingestion.py` | It is `NEW`, `CHANGED` or `STILL_OPEN`. A hash of the text decides |
| 5. Is it the same job as before? | `find_job()` in `service.py` | Company, board and requisition number first, then the address |
| 6. Jobs that are gone are counted | `reconcile_complete_board()` in `reconciliation.py` | Only after a complete visit. A failed visit proves nothing |
| 7. A quick filter | `triage()` in `triage.py` | Only the title and the place, so it is cheap |
| 8. The exact page is opened | `verify_exact_job()` in `verification.py` | Each kind of answer has its own result. "Could not tell" is not "closed" |
| 9. The best ones are chosen | `select_recommendations()` in `recommendations.py`, `assess()` in `assessment.py` | Pages, files and messages all use this one choice |
| 10. A message is sent | `send_telegram_direct_apply_notifications()` in `notifications.py` | Each delivery is saved, so nothing is sent twice |

Then answer these without looking: why does a board that answers with an error not close its jobs? What stops two workers from doing the same work?

## Where things live

| Subject | File |
|---|---|
| API addresses | `job_intelligence/main.py` |
| Pages, forms, sign in | `job_intelligence/ui.py` |
| Passwords, sessions, tokens | `job_intelligence/security.py` |
| Saving and finding jobs | `job_intelligence/service.py` |
| Work started from a page, done later by a worker | `job_intelligence/operations.py` |
| Finding new companies and boards | `discovery.py`, `public_feeds.py`, `ats_board_discovery.py`, `ats_directory_discovery.py`, `company_site_discovery.py` |
| Files to download | `job_intelligence/crawler/export.py` |
| Picking up after a crash | `job_intelligence/crawler/recovery.py` |
| The log's format | `job_intelligence/crawler/observability.py` |
| Services that run on a computer all day | `ops/` |

## The tables that matter most

| Table | Holds |
|---|---|
| `companies`, `crawl_queue` | Whom to visit, and when next |
| `crawl_runs`, `crawl_attempts` | Each run, and each company's visit with its error |
| `raw_job_observations` | Exactly what a board said |
| `jobs`, `job_snapshots`, `job_state_events` | One row for each job, its text over time, and what changed |
| `verification_attempts` | What the exact page answered |
| `operation_jobs` | Work waiting for the worker |

## Find the code behind anything you see

`git grep` searches only this project's files, so it is quick and needs nothing installed.

| You have | Search for it like this |
|---|---|
| An address, `/ui/runs` | `git grep -n '"/ui/runs' -- '*.py'` |
| A command, `verify-run` | `git grep -n '"verify-run"' -- '*.py'` |
| An error code, `RATE_LIMITED` | `git grep -n RATE_LIMITED -- '*.py'` |
| A function, and who calls it | `git grep -n "find_job("` |
| A table, and who uses it | Find its class in `models.py`, then `git grep -n "models.CrawlAttempt"` |
| A test for something | `git grep -n "def test_" -- tests` |

In VS Code: `Ctrl+Shift+F` searches everything, `F12` jumps to a function, `Shift+F12` lists who calls it, `Alt+Left` goes back. On a phone, open the repository on github.com and use its search box.

## Change something safely

1. Make a branch: `git switch -c what-i-am-doing`.
2. Find the test closest to your change and run only that one ([how](DEBUGGING.md#run-one-test)).
3. Write the test for your change first, and watch it fail.
4. Change the code until it passes, then run all tests.
5. A table change needs a new migration: change `models.py`, then `.venv/bin/alembic revision --autogenerate -m "what changed"`, and read the file it makes.

The rules behind the design are in the [engineering reference](engineering/system.md).

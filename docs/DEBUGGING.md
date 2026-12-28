# Find out what went wrong

Everything here works without an AI tool. If you use one, see [the last part](#with-an-ai-tool). For the running service, see [crawler operations](runbooks/crawler-operations.md).

## The method

1. **Make it happen again.** Write down the exact command or steps.
2. **Read the whole error.** In a Python error the last line says what happened, and the lines above it say where. Look for the lowest line that names `job_intelligence/`.
3. **Say what you expect** and what happens instead, in one sentence.
4. **Cut the path in half.** Is the row already wrong in `jobs`? Then the page is fine, and the crawl is not.
5. **Change one thing at a time**, and put it back if it did not help.
6. **Write a test** that fails because of the bug. Then fix it.

## 1. Read the log

The web app writes to the terminal where you started it: each request with its answer, and a full trace for each unexpected error. A `career-crawler` command writes one line of JSON for each event:

```sh
.venv/bin/career-crawler daily-run 2>&1 | tee run.log
grep '"level":"ERROR"' run.log
```

`failure_class` says what kind of failure it was, and an unexpected one has the full trace in `exception`. For the installed services, use `journalctl -u career-crawler.service --since today`.

## 2. See every query

```sh
JOB_INTELLIGENCE_LOG_SQL=true .venv/bin/python -m job_intelligence
```

Open a page once and read what it asks the database. This is also the quickest way to learn what a page does. The values are hidden, because some are private.

## 3. Look in the database

```sh
docker compose exec postgres psql -U job_intelligence job_intelligence
```

`\dt` lists the tables, `\d jobs` shows one, `\q` leaves. Reading is always safe. To try a change, type `BEGIN;` first and `ROLLBACK;` after.

```sql
-- How did the last runs go?
SELECT id, started_at, status, metrics FROM crawl_runs ORDER BY started_at DESC LIMIT 5;

-- What failed, and why?
SELECT c.name, a.failure_class, left(a.error_message, 100) AS error, a.started_at
FROM crawl_attempts a JOIN crawl_queue q ON q.id = a.queue_item_id JOIN companies c ON c.id = q.company_id
WHERE a.status = 'FAILED' ORDER BY a.started_at DESC LIMIT 20;

-- What happened to one job?
SELECT e.occurred_at, e.event_type FROM job_state_events e JOIN jobs j ON j.id = e.job_id
WHERE j.external_requisition_id = '12345' ORDER BY e.occurred_at;

-- Why is a job not on the shortlist? Look at its latest answer.
SELECT j.title, j.current_status, v.status, v.failure_class, v.india_eligibility, v.verified_at
FROM verification_attempts v JOIN jobs j ON j.id = v.job_id ORDER BY v.verified_at DESC LIMIT 20;

-- Is work stuck?
SELECT id, operation_type, status, error_message FROM operation_jobs WHERE status <> 'SUCCEEDED' LIMIT 20;
```

A job reaches the shortlist only when all of this is true: it is `OPEN`, its latest answer is `PASS`, that answer is less than 24 hours old, and `assess()` gives it `REVIEW_PRIORITY`.

## 4. Stop the program and look inside

Python has a debugger built in. Write `breakpoint()` on a line of its own where you want to stop, then run the test or the command. The program pauses there:

| Type | To |
|---|---|
| `p job.title` | see a value (`pp` for a long one) |
| `n` | run this line |
| `s` | go into the function |
| `w` | see how it got here |
| `c` | carry on |
| `q` | stop |

To pause exactly where a test fails, add nothing and run it with `--pdb`:

```sh
.venv/bin/pytest tests/test_triage.py -x --pdb
```

**In VS Code:** install the "Python" extension, click left of a line number to add a red dot, press `F5` and choose **Web app** or **Tests in this file**. Take every `breakpoint()` out before you commit: `git grep -n "breakpoint()" -- '*.py'`.

## Run one test

Tests empty their tables, so they have their own database on port 54330. **Never point them at port 54329.**

```sh
docker compose up -d postgres-test
JOB_INTELLIGENCE_DATABASE_URL=postgresql+psycopg://job_intelligence:test-local-only@127.0.0.1:54330/job_intelligence_test .venv/bin/alembic upgrade head
.venv/bin/pytest tests/test_crawler_runner.py -v
.venv/bin/pytest -k "duplicate or dedup"
.venv/bin/pytest --lf
```

`-k` chooses by name, `--lf` runs only what failed last time, `-x` stops at the first failure, `-l` shows the values.

## When it says…

| Message | Usual reason |
|---|---|
| `Set POSTGRES_PASSWORD in .env` | There is no `.env`: `cp .env.example .env`, then fill it in |
| `password authentication failed` | The password in `JOB_INTELLIGENCE_DATABASE_URL` and `POSTGRES_PASSWORD` differ |
| `connection refused` on 54329 or 54330 | `docker compose up -d postgres` or `postgres-test` |
| `relation … does not exist`, `UndefinedColumn` | `.venv/bin/alembic upgrade head` |
| `No module named job_intelligence` | `.venv/bin/pip install -e '.[test]'` |
| An API call answers 401 | The token: `Authorization: Bearer …` |
| A form answers 403 | No `csrf_token`, or the page needs an administrator |
| An API call answers 409 | Two records claim the same job. They are never merged by themselves. See `find_job()` |
| `RATE_LIMITED`, `RETRYABLE_SOURCE_FAILURE` | The board's side. It is tried again in an hour |
| `SOURCE_OR_PARSE_FAILURE` | The board probably changed its format. Look at its adapter |

## Tests that fail today

On 28 December 2026, 110 tests pass and 5 fail. The program works; its rules changed and these tests did not follow. They are left as they are, because finding this out is good practice. Decide for each one whether the test or the code is right, then change that one:

| Test | Start here |
|---|---|
| `test_redirect_to_careers_is_unverifiable_not_closed` | Read its name, then its last lines |
| `test_nonexistent_exact_requisition_is_terminal_but_retains_job_history` | Compare it with the one above |
| `test_verified_shortlist_requires_latest_attempt_to_pass` | What does `NOW` say at the top of the file? What does `select_recommendations()` ask of the date? |
| `test_ui_exports_full_run_and_verified_shortlist` | The same question, then look at `result_code` in `export.py` |
| `test_telegram_selection_does_not_truncate_before_tech_filtering` | How many values does the pretend database give, and how many does `_eligible_jobs()` expect? |

When all pass, delete this part.

## Ask Git

```sh
git log --oneline -15                                             # what changed lately
git log -L :find_job:job_intelligence/service.py                  # every change to one function
git log -S "REVIEW_PRIORITY" --oneline                            # when some words came or went
git blame -L 36,52 job_intelligence/service.py                    # who last changed each line
git show 1a2b3c4                                                  # one change in full
git diff                                                          # what you changed and have not saved
```

**It worked last week.** Let Git find the change that broke it. It tries the middle version, then the middle of what is left:

```sh
git bisect start
git bisect bad                      # this version is broken
git bisect good 1a2b3c4             # this one worked
git bisect run .venv/bin/pytest -q tests/test_triage.py
git bisect reset                    # always finish with this
```

This repository began with one big commit, so Git can only tell you about changes made after it.

**Undo.** `git restore FILE` drops your unsaved change to a file for good. `git stash` puts changes aside and `git stash pop` brings them back. `git revert 1a2b3c4` undoes a shared change with a new one. `git reflog` finds commits that you think are lost.

## With an AI tool

[AGENTS.md](../AGENTS.md) gives AI coding tools this project's rules and commands. Claude Code, Codex, Cursor and Copilot can read it from the project's main folder. Never paste a token or your `.env`. Ask for evidence, not only an answer:

- "Which functions run for `career-crawler daily-run`? List them in order, with file and line."
- "Here is the error. Name the three most likely causes, and how to check each. Do not change anything yet."
- "Write a test that fails because of this bug. Stop there."

Then check it yourself: open the lines it names, run the test, and read `git diff` before you commit. If you cannot explain the change, do not keep it.

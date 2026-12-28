# Instructions for AI coding tools

Job Intelligence finds jobs on official boards, checks each one, and keeps its history. Python 3.12, FastAPI, SQLAlchemy, PostgreSQL 16. Read `docs/FIND-YOUR-WAY.md` for the map and `docs/DEBUGGING.md` for logs, breakpoints and tests. `docs/engineering/system.md` has the rules behind the design.

This file is for changing the code. An assistant that *uses* the running system to save jobs reads `docs/agents/job-scan-entry-v1.md`.

## Commands

| To | Run |
|---|---|
| Set up | See "Local setup" in `README.md` |
| Start the web app | `.venv/bin/python -m job_intelligence` |
| All tests | `docker compose up -d postgres-test`, then `.venv/bin/pytest -q` |
| One test | `.venv/bin/pytest tests/test_triage.py -k name -v` |
| Do the tables match the code? | `.venv/bin/alembic check` |
| Check that the guides name real files | `python3 docs/check_guides.py` |

Five tests failed before you came. They are listed in `docs/DEBUGGING.md` and left for the owner to practise on. Do not fix them unless asked, and do not count them as your own.

## Rules that must not break

- **Tests empty their tables.** Run them only against port 54330. Never use port 54329, which holds real data.
- One job is company, board and exact requisition number. A conflict answers `409`. Never merge by yourself.
- A failed or partial visit never closes a job.
- What a board said and what a person thinks of it stay in separate tables.
- `select_recommendations()` is the only place that chooses jobs. Pages, files and messages all use it.
- Every address that the server fetches goes through `validate_public_https_url()`.
- Every form needs `require_csrf`. Every page needs `require_ui_user` or `require_admin`.
- Never print or save a token, a password, or a person's details.
- A table change is a new file in `migrations/versions/`. Never edit an old one.
- Tests never call a real website. Use `httpx.MockTransport`.

## How to work here

1. Say which files and lines you looked at before you explain a cause.
2. For a bug, write a failing test first. Do not change a test to make it pass, unless the owner agrees that the rule changed.
3. Keep the change small. Do not rename or tidy other code on the way.
4. Report what you ran and what you did not.
5. Do not run a crawl, send a message, commit or push, unless asked.
6. If you move or rename a file or function that the guides name, update the guides.

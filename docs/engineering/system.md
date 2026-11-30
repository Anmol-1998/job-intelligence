# Engineering reference

## Boundaries and responsibilities

`main.py` owns the bearer-authenticated API and application assembly. `ui.py` owns session-authenticated server-rendered workflows. `service.py` implements canonical job and scan persistence. `models.py` is the authoritative relational model. `crawler/` contains ATS adapters, bounded execution, queue leasing, ingestion, reconciliation, verification, exports, recovery, and staging synchronization. PostgreSQL is the only source of truth; CSV and Google Sheets are transports.

Facts and evidence include source URLs, requisition identity, raw observations, snapshots, verification attempts, availability, timestamps, provenance, and state events. Human interpretations—fit scores, gaps, decisions, priorities, rationale, and next actions—remain separate review records. Applications, timelines, reviews, and resume variants are owned per user; shared job evidence is not.

## Identity and transactions

Job identity is company plus ATS provider plus exact external requisition ID, falling back to normalized canonical URL. Conflicting matches fail with `409`; automatic merging is prohibited. URL normalization removes fragments and `utm_` parameters. An unchanged `(job_id, content_hash)` snapshot is not duplicated.

A crawler observation, canonical update, changed snapshot, discovery occurrence, and state event commit atomically. Queue claims use row locks with `SKIP LOCKED`, expiring leases, and cursor checkpoints after each committed page. Partial or failed boards never provide closure evidence. One authoritative complete absence produces `DISAPPEARED`; a second consecutive complete absence produces `CLOSED`.

## Security and trust boundaries

API clients use one bearer token; browser clients use signed, versioned, expiring HttpOnly sessions and CSRF tokens. Login lockout, forced temporary-password changes, session revocation, roles, and cross-user `404` isolation are deliberate controls. The application is loopback-only by default. Remote exposure requires TLS, secure cookies, independently managed secrets, and an explicit deployment review.

## Migrations and tests

Create schema changes with Alembic, review generated SQL, migrate the isolated database first, and run `alembic check`. Never aim integration tests at port 54329: fixtures truncate tables. The test database is `job_intelligence_test` on port 54330.

```bash
JOB_INTELLIGENCE_DATABASE_URL=postgresql+psycopg://job_intelligence:test-local-only@127.0.0.1:54330/job_intelligence_test .venv/bin/alembic upgrade head
.venv/bin/pytest -q
JOB_INTELLIGENCE_DATABASE_URL=postgresql+psycopg://job_intelligence:test-local-only@127.0.0.1:54330/job_intelligence_test .venv/bin/alembic check
python3 -m compileall -q job_intelligence migrations tests
git diff --check
```

Adapter changes require redacted regression fixtures. Identity, transaction, reconciliation, authorization, and export changes require database integration coverage. UI changes require desktop/mobile render checks in addition to request tests.

## Extension rules and invalidating assumptions

Extend existing tables and workflows rather than introducing parallel persistence. A new ATS belongs behind the adapter interface and must classify rate limits, transient failures, terminal pages, JavaScript walls, and incomplete scans conservatively. The closure model assumes a provider scan can be proven complete; otherwise the adapter must withhold closure evidence. Single-node assumptions become invalid if the service is exposed remotely or operated by multiple application instances; review secret management, session coordination, task ownership, and observability first.

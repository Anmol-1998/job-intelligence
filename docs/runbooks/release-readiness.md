# Release readiness and adversarial gates

Do not describe this product as production- or client-ready because it starts, looks complete, or
passes only unit tests. Readiness requires evidence for every gate below.

## Automated release gate

- Run `ops/release-check.sh` from an unrestricted host. It performs the checks below, runs
  PostgreSQL-backed tests only against the isolated `postgres-test` service on port 54330, and
  fails closed if the operational `.env` still contains development placeholders.
- `docker compose config --quiet`
- isolated PostgreSQL 16 test service on port 54330
- `alembic upgrade head` and `alembic check` against the isolated database
- all collected tests pass; no operational-database test execution
- `python -m compileall -q job_intelligence migrations tests`
- `git diff --check`
- `systemd-analyze verify ops/systemd/*.service ops/systemd/*.timer`

## Discovery evidence

- Every ATS tenant has an HTTPS provenance URL, method, and verification timestamp.
- Candidate occurrences retain each source independently after URL deduplication.
- Restricted/authenticated/CAPTCHA sources are reported as gaps, never bypassed.
- Search credentials are absent from logs, errors, exports, and UI.
- Company-site discovery respects robots policy, rejects redirects/private targets, caps response
  size and sitemap traversal, and treats JavaScript walls as unsupported evidence.
- Public feed discovery preserves source attribution, respects each provider's published access
  limits, and keeps aggregator leads separate from official-page verification.
- A weekly benchmark set records known fresh openings, discovered openings, verification successes,
  duplicates, false positives, missed sources, and discovery delay. No “comprehensive” claim is made
  without measured recall and a stated benchmark scope.

## Failure and concurrency probes

- Double-click and simultaneous timer/UI triggers create one active daily operation.
- Stop the web service after queueing; the worker still completes or records failure.
- Kill the worker mid-run; stale operation and crawler leases recover without false closures.
- One failed source produces source-health evidence and cannot provide closure evidence.
- Replay the same lead import and crawl without duplicate canonical jobs or snapshots.
- Exact 404/410 closes the official requisition while retaining history; redirects and JavaScript
  walls remain technically unverifiable.
- Restore the latest backup into an isolated database and compare authoritative counts.

## Browser and accessibility matrix

Render and interact at minimum at 390×844, 768×1024, 1366×768, and 1920×1080 in a supported
browser. Cover login, forced-password flow, overview, runs/operations, discovery, candidate
promotion, jobs, shortlist, review, applications, resumes, users, exports, empty states, validation
errors, partial/failure states, and sign-out.

Verify keyboard-only operation, visible focus, logical heading order, explicit form labels,
accessible names, status text independent of color, table overflow, 200% zoom, reduced motion,
contrast, screen-reader announcements, and safe external-link behavior.

## Deployment and client gates

- PostgreSQL, web, worker, and timers survive reboot with loopback-only binding.
- HTTPS termination is configured before any non-loopback access; secure cookies are enabled.
- Secrets are unique per environment, mode 0600, excluded from version control, and rotation-tested.
- Three unattended 30-minute runs complete with reconciled counts before declaring the timer
  production-ready.
- Logs have retention and contain no credentials or candidate personal data.
- Backup, restore, migration rollback decision, and service rollback are rehearsed.
- A real user completes onboarding, discovery review, promotion, application tracking, and export
  without developer assistance; observed failures become release-blocking issues.
- Privacy notice, retention policy, support ownership, and incident response exist before external
  client data is accepted.

## Current evidence state

This file is a gate definition, not proof. Update it only with dated command output, screenshots,
benchmark artifacts, or signed acceptance evidence. Missing evidence means not ready.

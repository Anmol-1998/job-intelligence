# Stakeholder workspace guide

The private workspace separates crawler facts from human judgment. Verification, requisition identity, availability, timestamps, provenance, snapshots, and state changes are evidence. Fit scores, decisions, gaps, priority, rationale, and next actions are explicit manual assessments; the product never presents an unreviewed job as a scored recommendation.

## Review dimensions

- **Engineering match**: APIs, databases, scalability, debugging, ownership, and experience level.
- **Stack match**: credible overlap with the requested languages, frameworks, and tools.
- **Transition value**: movement toward stronger backend, platform, and product-engineering work.
- **Opportunity quality**: company, scope, product, responsibility, and likely career upside.
- **Interview probability**: a calibrated estimate after gaps, positioning, ATS risk, and freshness are considered.

Scores are 0–100 and may be left blank when evidence is insufficient. Decisions are `RESEARCH`, `APPLY`, `REFERRAL_FIRST`, `WATCH`, or `SKIP`; priority runs from `P0` to `P3`. Every gap must be classified as `blocker`, `significant`, `learnable`, or `minor`, so one weak keyword match cannot silently outweigh strong engineering fit.

## Daily operating loop

1. Confirm crawl health and exact verification on the overview.
2. Work the decision queue, prioritizing fresh verified roles and completing evidence-backed assessments.
3. Execute dated next actions; choose referral-first only when the delay is justified by a realistic path.
4. Record the application method, resume variant, referral contact, status changes, and timeline events.
5. Review outcomes weekly. If roughly 50 targeted applications produce few callbacks, investigate positioning, resume evidence, targeting, and referrals rather than merely expanding discovery volume.

UI access uses named admin/user accounts, expiring sessions, CSRF protection, and per-user ownership. Keep the service bound to loopback unless deploying behind a production TLS reverse proxy; bearer protection remains separate on API routes.

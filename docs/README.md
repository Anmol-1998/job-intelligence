# Documentation index and completion gate

Documentation is part of the finished system, not an optional follow-up. Before a client or API version is considered complete, its behavior must be covered through the entry paths below.

Accepted product policies:

- [Privacy notice](policies/privacy-notice.md)
- [Data-retention policy](policies/data-retention.md)
- [Incident-response runbook](policies/incident-response.md)

Current entry paths:

- [API and automation clients](clients/api-automation.md)
- [Private web client](clients/private-web-ui.md)
- [Stakeholder workspace](clients/stakeholder-workspace.md)
- [Engineering reference](engineering/system.md)
- [Crawler operations and diagnostics](runbooks/crawler-operations.md)
- [Release readiness and adversarial gates](runbooks/release-readiness.md)
- [AI job-scan entry path, v1](agents/job-scan-entry-v1.md)

## Required entry paths

### Client integration

Audience: a human or program integrating an API client.

For every supported client, document:

- Purpose and supported workflow
- Authentication and secret handling
- Base URL and local/remote constraints
- Exact endpoint sequence
- Request and response examples
- Idempotency and retry behavior
- Dedupe and change-detection behavior
- Expected rejection/error handling
- Compatibility/version requirements

Initial client set:

- ChatGPT daily scanner
- Codex/local automation
- Manual API client such as Bruno or curl
- Future dashboard or operational UI

Client-specific instructions should live under `docs/clients/` after the contract is stable.

### Engineering

Audience: an engineer changing or extending the system.

Document:

- System boundaries and module responsibilities
- Database model and fact/evidence/interpretation/history separation
- Exact requisition identity and URL-normalization rules
- Transaction and concurrency behavior
- Migration workflow
- Authentication and trust boundaries
- Testing strategy and fixtures
- Important decisions and invalidating assumptions
- How later phases extend Phase 1 without parallel persistence

Engineering documentation should live under `docs/engineering/`.

### Diagnostics and operations

Audience: a person investigating incorrect state or an unhealthy service.

Document:

- Startup and health checks
- Database and migration checks
- Safe inspection queries
- Common API errors and likely causes
- Identity-conflict and ambiguous-lookup diagnosis
- Snapshot/change-detection diagnosis
- Scan reconciliation and abandoned-run handling
- Backup, restore, and recovery procedures
- Secret rotation and suspected-exposure response
- Log locations and redaction expectations

Diagnostic documentation should live under `docs/runbooks/`.

### Minimal AI-agent entry path

Audience: an AI agent that needs enough context to use the system correctly without loading the entire documentation set.

Create one short, versioned entry document containing only:

- The source-of-truth rule
- Authentication mechanism without embedding a secret
- Daily scan endpoint sequence
- Exact identity precedence
- Mandatory persistence of rejected discoveries
- Lookup short-circuit rules
- Snapshot hash/change-detection rules
- Fact versus interpretation boundary
- Compact request/response examples
- Explicit prohibited behaviors
- Links to deeper client and diagnostic documentation

Keep this entry path token-efficient. It must not reproduce the complete schema or API reference. Its eventual location is `docs/agents/job-scan-entry.md`.

## Definition of documented

A feature or client is not documented merely because its endpoint appears in the root README. Completion requires:

1. A successful clean-machine setup path.
2. At least one realistic end-to-end example.
3. Expected failure and retry behavior.
4. A diagnostic path for incorrect or ambiguous state.
5. Tests or verification commands that correspond to the documented behavior.
6. No real credentials, tokens, email data, or sensitive application details in examples.

## Timing

Write the final client guides and minimal agent entry path after the relevant API contract stabilizes. Update engineering and diagnostic documentation alongside consequential schema, identity, security, or operational changes. Documentation verification is the final release gate after implementation and tests.

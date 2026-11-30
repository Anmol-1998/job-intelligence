# Incident-response runbook

## Ownership

The workspace operator is accountable for triage, containment, recovery, and communication. A
deployment-specific support contact and backup operator must be recorded before external client
onboarding.

## Initial response

1. Record the time, affected service, suspected data, symptoms, and the last known-good backup.
2. Restrict remote access and stop the affected web, worker, or crawler service if continued access
   could increase exposure.
3. Preserve redacted logs, audit events, service status, and relevant database metrics. Do not copy
   passwords, bearer tokens, OAuth material, application notes, or personal contact data into the
   incident record.
4. Classify the event as availability, integrity, confidentiality, or credential exposure and
   identify potentially affected users.

## Credential or session exposure

Rotate the affected database, API, session, or Google OAuth secret in the service manager and
restart the service. Revoke browser sessions by changing the session secret or account session
version. Revoke OAuth access through Google when applicable. Confirm the operational database role
and application `DATABASE_URL` are changed together.

## Recovery and closure

Restore only into an isolated database for investigation or validation. Never use the restore test
to overwrite production. After containment, verify migrations, authoritative table counts, active
leases, latest run status, and export integrity. Rehearse service rollback if a release caused the
incident. Notify affected users and regulators when required by the applicable contract or law.

Close with a dated cause, impact, actions taken, follow-up owner, and a prevention test or control.

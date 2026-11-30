# Data-retention policy

This is the retention baseline for the current private workspace. The workspace operator reviews
retention at least quarterly and records exceptions for an active application or incident.

| Data | Baseline retention | Disposal / review |
|---|---|---|
| User accounts and security audit events | While the account is active; 90 days after disablement unless needed for an incident | Disable the account, revoke sessions, then remove or anonymize records under the deployment’s approved process |
| Reviews, applications, timelines, and resume metadata | While the user needs the workspace; remove on an approved user request | Operator-managed deletion; preserve only the minimum audit evidence required |
| Job observations and snapshots | While useful for current or historical job-search analysis | Review stale source evidence quarterly; remove obsolete exports and expired historical data after confirming it is not needed |
| CSV exports and backups | Operational need only; backups are retained for 14 days by the supplied backup script | Delete expired exports/backups and verify that no secrets are present |
| Service logs | 30 days recommended, subject to incident hold | Configure supervisor/journal retention and redact credentials and candidate personal data |
| Google Sheets staging data | Under the Google account owner’s retention controls | Reconcile to PostgreSQL, then remove stale staging rows or the staging sheet when no longer needed |

The current application does not provide self-service data deletion or an automatic database purge
job. Until those controls are added, the workspace operator must execute and record deletion
requests manually before accepting external client data.

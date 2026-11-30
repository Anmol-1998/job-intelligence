# Privacy notice

This notice describes the current Job Intelligence workspace baseline for the private
job-discovery and application-tracking service. The deployment owner must review it for the
actual jurisdiction and client contract before accepting external data.

## Data handled

- Account email, display name, password hash, session state, and security audit events.
- Public job facts and source evidence collected from permitted public ATS or careers pages.
- User-entered reviews, fit assessments, application status and timeline notes, referral details,
  and resume-variant metadata.
- Operational metrics and redacted service logs.

The crawler is not intended to collect candidate resumes, candidate contact details, or other
personal data from job pages. Do not put secrets, passwords, OAuth tokens, or unnecessary personal
information in job descriptions, notes, fixtures, exports, or support artifacts.

## Use and sharing

The data is used to discover, verify, assess, and track job opportunities for the workspace owner
and its authorized users. PostgreSQL is the source of truth. CSV files and Google Sheets are
staging/export transports only. Google synchronization is opt-in and requires the user’s OAuth
authorization. The private UI and API must remain loopback-only or sit behind an approved HTTPS
termination layer.

User-owned reviews, applications, timelines, and resume variants are isolated by account. Do not
share accounts. Administrators can operate the crawler and provision or disable users.

## Requests and incidents

The workspace operator handles access, correction, deletion, and security requests through the
deployment’s support channel. Suspected exposure follows
[the incident-response runbook](incident-response.md). Applicable legal and contractual
requirements take precedence over this internal baseline.

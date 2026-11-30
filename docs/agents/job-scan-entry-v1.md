# AI job-scan entry path v1

- PostgreSQL is authoritative. CSV and Google Sheets are staging transports only.
- Authenticate with `Authorization: Bearer <JOB_INTELLIGENCE_API_TOKEN>`; never print or persist the token.
- Daily sequence: context -> create run -> lookup -> upsert verified facts -> persist every accepted/rejected discovery -> finish run.
- Identity precedence: company + ATS provider + exact requisition ID, then normalized canonical URL. A conflict is `409`; never merge automatically.
- Lookup may short-circuit creation only after exact identity is established. It does not suppress a changed snapshot.
- Normalize away URL fragments and `utm_` parameters. Do not discard rejected URLs; store them with a reason.
- Snapshot identity is `(job_id, content_hash)`. Replaying unchanged evidence must not create a duplicate.
- Source facts, verification evidence, and history are not assessment. Keep scores, gaps, decisions, and priority in review records.
- Local automatic discovery may ingest public Remote OK, We Work Remotely, Remotive, Himalayas,
  Jobicy, and Arbeitnow feeds; preserve attribution and treat those records as unverified leads
  until the official application page is checked. It may also discover candidate ATS tenants from
  public archive indexes, but only live ATS API validation can promote a tenant to the queue.
- Prohibited: guessing ATS tenants, treating partial scans as closure evidence, manually merging conflicts, inventing professional experience, exposing secrets, making staging authoritative, or modifying the existing ChatGPT schedule.

```json
{"source":"chatgpt-daily","scan_version":"0.1","metadata":{}}
```

```json
{"results":[{"job_id":null,"discovered_url":"https://example.invalid/job/123","result":"REJECTED","reason":"Not India eligible"}]}
```

See [API and automation clients](../clients/api-automation.md) and [crawler operations](../runbooks/crawler-operations.md).

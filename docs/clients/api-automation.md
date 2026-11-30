# API and automation clients

## Purpose and compatibility

The version `0.1` API supports the existing ChatGPT daily scanner, local Codex automation, and manual clients such as curl. PostgreSQL is authoritative; clients must not treat CSV or Google Sheets as authoritative state. The service requires Python 3.12 or newer and binds to `http://127.0.0.1:8090` by default. Remote use requires TLS termination and separately managed secrets.

The local crawler's `daily-run --discover-sources` path also refreshes due public discovery feeds:
Remote OK, We Work Remotely, Remotive, Himalayas, Jobicy, and Arbeitnow. These feeds generate
candidate evidence with attribution; they do not bypass restricted sites or turn an aggregator
listing into an official verified job. Feed polling is source-specific and throttled.

Set `JOB_INTELLIGENCE_API_TOKEN` to a long random value and send it only in the `Authorization: Bearer <token>` header. Do not place it in URLs, examples, logs, prompts, or committed files.

## Daily scan sequence

1. Read `GET /api/v1/context/job-scan` and use its existing facts to avoid redundant discovery.
2. Create a run with `POST /api/v1/scan-runs`.
3. For each discovery, call `GET /api/v1/jobs/lookup`. Use provider plus exact requisition ID when both are known; otherwise use canonical URL.
4. Upsert verified facts with `POST /api/v1/jobs/upsert`.
5. Persist every accepted and rejected discovery with `POST /api/v1/scan-runs/{id}/results`; rejection is evidence, not disposable output.
6. Finish the run with `PATCH /api/v1/scan-runs/{id}` only after all results have been persisted.

## Compact curl example

```bash
export JOB_API=http://127.0.0.1:8090
read -rsp 'API token: ' JOB_TOKEN; echo
curl -sS -H "Authorization: Bearer $JOB_TOKEN" "$JOB_API/health"
curl -sS -X POST "$JOB_API/api/v1/scan-runs" \
  -H "Authorization: Bearer $JOB_TOKEN" -H 'Content-Type: application/json' \
  -d '{"source":"manual","scan_version":"0.1","metadata":{"purpose":"smoke-test"}}'
```

The create response contains `scan_run_id` and `started_at`. A result batch has the form:

```json
{"results":[{"discovered_url":"https://example.invalid/jobs/123","discovered_title":"Backend Engineer","discovered_company":"Example","result":"REJECTED","reason":"Exact page unavailable"}]}
```

## Identity, change detection, and retries

Canonical identity precedence is company plus ATS provider plus exact requisition ID, then normalized canonical URL. Tracking parameters beginning with `utm_` and fragments are removed. If exact identity and URL resolve to different jobs, the API returns `409` and never merges them automatically.

Snapshots are append-only by `(job_id, content_hash)`. Compute the SHA-256 hash from normalized evidence consistently; replaying the same hash does not create a second snapshot. Scan results are unique within a run by normalized URL. After a timeout or connection loss, perform lookup before retrying a job upsert and resend the same logical result. Do not retry `409` until the identity conflict is investigated. Back off on transient transport errors; bearer failures require corrected configuration.

## Errors and diagnosis

- `401`: missing or incorrect bearer token.
- `404`: referenced run, job, or application does not exist.
- `409`: duplicate result or conflicting identity; inspect both identifiers before changing data.
- `422`: malformed body or lookup without provider/requisition or canonical URL.
- `5xx` or transport failure: preserve input, inspect service/database health, then safely replay.

Use the [operations runbook](../runbooks/crawler-operations.md). API behavior is covered by `tests/test_workflows.py`, `tests/test_auth.py`, and crawler-specific test modules.

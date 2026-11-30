from datetime import datetime, timezone


NOW = "2026-08-22T06:30:00Z"


def start_scan(client):
    response = client.post("/api/v1/scan-runs", json={"source": "CHATGPT", "scan_version": "contract-demo-1"})
    assert response.status_code == 201, response.text
    return response.json()["scan_run_id"]


def upsert(client, company, provider, req_id, url, title, location, eligibility, content, status="OPEN"):
    return client.post("/api/v1/jobs/upsert", json={
        "company": {"name": company},
        "job": {
            "ats_provider": provider, "external_requisition_id": req_id,
            "canonical_url": url, "title": title, "location_text": location,
            "country_code": "IN" if eligibility.startswith("VERIFIED_INDIA") else "US",
            "work_mode": "HYBRID", "india_eligibility": eligibility,
            "employment_type": "FULL_TIME", "current_status": status,
            "application_available": True,
        },
        "snapshot": {
            "captured_at": NOW, "description_text": content,
            "apply_available": True, "india_eligibility": eligibility,
            "content_hash": ("a" if company == "Socure" else "b" if company == "Mastercard" else "c") * 64,
        },
    })


def test_requires_authentication():
    from fastapi.testclient import TestClient
    from job_intelligence.main import app
    assert TestClient(app).get("/health").status_code == 401


def test_socure_us_rejection_is_recognized_tomorrow(client):
    scan_id = start_scan(client)
    url = "https://jobs.ashbyhq.com/socure/d40ea2d5-8b9d-4168-aeee-e63387d25ba9"
    created = upsert(client, "Socure", "ashby", "d40ea2d5-8b9d-4168-aeee-e63387d25ba9", url,
                     "Software Engineer II", "Seattle / San Francisco / New York", "NOT_INDIA_ELIGIBLE", "US-only role")
    assert created.status_code == 200, created.text
    job_id = created.json()["job_id"]
    result = client.post(f"/api/v1/scan-runs/{scan_id}/results", json={"results": [{
        "job_id": job_id, "discovered_url": url, "discovered_title": "Software Engineer II",
        "discovered_company": "Socure", "result": "INDIA_NOT_ELIGIBLE",
        "reason": "Official exact requisition lists only US locations",
    }]})
    assert result.status_code == 201, result.text

    tomorrow = client.get("/api/v1/jobs/lookup", params={"ats_provider": "ashby", "requisition_id": "d40ea2d5-8b9d-4168-aeee-e63387d25ba9"})
    body = tomorrow.json()
    assert body["known"] is True
    assert body["job_id"] == job_id
    assert body["last_rejection_reason"] == "Official exact requisition lists only US locations"
    assert body["already_applied"] is False


def test_mastercard_application_is_durable_lookup_state(client):
    url = "https://careers.mastercard.com/us/en/job/R-999999/Software-Engineer-II"
    job_response = upsert(client, "Mastercard", "workday", "R-999999", url,
                          "Software Engineer II", "Pune, India", "VERIFIED_INDIA", "India role")
    job_id = job_response.json()["job_id"]
    application = client.post("/api/v1/applications", json={
        "job_id": job_id, "applied_at": NOW, "method": "COLD", "status": "APPLIED",
    })
    assert application.status_code == 201, application.text
    lookup = client.get("/api/v1/jobs/lookup", params={"ats_provider": "workday", "requisition_id": "R-999999"}).json()
    assert lookup["already_applied"] is True
    assert lookup["application_status"] == "APPLIED"


def test_new_verified_india_job_appears_in_context_and_snapshot_is_idempotent(client):
    url = "https://boards.greenhouse.io/example/jobs/1234567"
    first = upsert(client, "Example India", "greenhouse", "1234567", url,
                   "Backend Engineer II", "Bengaluru, India", "VERIFIED_INDIA", "Backend APIs and PostgreSQL")
    assert first.json()["created"] is True
    assert first.json()["snapshot_created"] is True
    second = upsert(client, "Example India", "greenhouse", "1234567", url + "?utm_source=test",
                    "Backend Engineer II", "Bengaluru, India", "VERIFIED_INDIA", "Backend APIs and PostgreSQL")
    assert second.json()["job_id"] == first.json()["job_id"]
    assert second.json()["created"] is False
    assert second.json()["snapshot_created"] is False
    context = client.get("/api/v1/context/job-scan").json()
    assert [j["job_id"] for j in context["open_interesting_jobs"]] == [first.json()["job_id"]]


def test_same_provider_requisition_across_companies_is_not_merged(client):
    first = upsert(client, "Company A", "custom-ats", "42", "https://a.example/jobs/42",
                   "Backend Engineer", "India", "VERIFIED_INDIA", "A")
    second = upsert(client, "Company B", "custom-ats", "42", "https://b.example/jobs/42",
                    "Backend Engineer", "India", "VERIFIED_INDIA", "B")
    assert first.json()["job_id"] != second.json()["job_id"]
    lookup = client.get("/api/v1/jobs/lookup", params={"ats_provider": "custom-ats", "requisition_id": "42"}).json()
    assert lookup["ambiguous"] is True
    resolved = client.get("/api/v1/jobs/lookup", params={"canonical_url": "https://a.example/jobs/42"}).json()
    assert resolved["job_id"] == first.json()["job_id"]


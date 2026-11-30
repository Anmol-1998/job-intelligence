from datetime import datetime, timezone

from fastapi.testclient import TestClient
from sqlalchemy import select

from job_intelligence import models
from job_intelligence.db import SessionLocal
from job_intelligence.main import app


NOW = datetime(2026, 8, 27, 15, 30, tzinfo=timezone.utc)


def _seed_job(db):
    company = models.Company(name="UI Example", company_key="ui-example")
    run = models.CrawlRun(started_at=NOW, finished_at=NOW, status="COMPLETED",
        metrics_json={"raw_occurrences": 1, "companies_attempted": 1, "companies_completed": 1,
            "requests": 1, "successes": 1, "failures": 0, "latency_ms_p95": 10})
    db.add_all((company, run)); db.flush()
    job = models.Job(company_id=company.id, ats_provider="greenhouse", external_requisition_id="ui-1",
        canonical_url="https://jobs.example/ui-1", title="Backend Engineer II", location_text="Pune, India",
        work_mode="HYBRID", india_eligibility="VERIFIED_INDIA", employment_type="FULL_TIME",
        first_seen_at=NOW, last_seen_at=NOW, current_status="OPEN", current_application_available=True)
    db.add(job); db.flush()
    db.add(models.RawJobObservation(crawl_run_id=run.id, company_id=company.id, job_id=job.id,
        source_channel="ATS_API", source_url=job.canonical_url, ats_provider="greenhouse",
        external_requisition_id="ui-1", title_raw=job.title, location_raw=job.location_text,
        description_raw="Backend APIs", observed_at=NOW, application_url=job.canonical_url,
        raw_payload={}, content_hash="d" * 64))
    db.add(models.VerificationAttempt(job_id=job.id, verified_at=NOW, status="PASS", http_status=200,
        resolved_url=job.canonical_url, exact_requisition_present=True, application_available=True,
        india_eligibility="VERIFIED_INDIA", evidence={"title_present": True}))
    db.commit()
    return company, run, job


def test_ui_requires_login_and_admin_renders_core_pages(client):
    with SessionLocal() as db:
        _, run, job = _seed_job(db); run_id, job_id = run.id, job.id
    with TestClient(app) as anonymous:
        assert anonymous.get("/ui", follow_redirects=False).status_code == 303
        assert "Welcome back" in anonymous.get("/login").text
    browser = client
    for path, expected in (("/ui", "Make the next move count."), ("/ui/runs", "Crawl runs"),
                (f"/ui/runs/{run_id}", "Company attempts"), ("/ui/jobs", "Canonical jobs"),
                (f"/ui/jobs/{job_id}", "Verification history"), ("/ui/shortlist", "Verified shortlist"),
                ("/ui/applications", "Applications"), ("/ui/review", "Decision workspace"),
                ("/ui/analytics", "Outcomes & funnel"), ("/ui/companies", "Company universe"),
                ("/ui/discovery", "Discovery coverage"),
                ("/ui/resumes", "Resume variants"), ("/ui/admin/users", "Users & access")):
        response = browser.get(path)
        assert response.status_code == 200, (path, response.text)
        assert expected in response.text


def test_queue_retry_and_application_workflow(client):
    with SessionLocal() as db:
        company, _, job = _seed_job(db)
        queue = models.CrawlQueueItem(company_id=company.id, ats_provider="greenhouse", ats_tenant="ui-example",
            priority=100, status="BLOCKED_RETRY", cursor_state={"offset": 10}, last_result="RATE_LIMITED")
        db.add(queue); db.commit(); queue_id, job_id = queue.id, job.id

    response = client.post(f"/ui/queue/{queue_id}/retry", follow_redirects=False)
    assert response.status_code == 303
    response = client.post(f"/ui/jobs/{job_id}/applications",
        content="method=REFERRAL&referral_person=Engineer&notes=Warm+introduction",
        headers={"Content-Type": "application/x-www-form-urlencoded"}, follow_redirects=False)
    assert response.status_code == 303
    with SessionLocal() as db:
        queue = db.get(models.CrawlQueueItem, queue_id)
        application = db.scalar(select(models.Application).where(models.Application.job_id == job_id))
        assert queue.status == "PENDING" and queue.next_scan_after is None and queue.cursor_state == {"offset": 10}
        assert application.status == "APPLIED" and application.application_method == "REFERRAL"

    response = client.post(f"/ui/applications/{application.id}/status", content="status=INTERVIEW",
        headers={"Content-Type": "application/x-www-form-urlencoded"}, follow_redirects=False)
    assert response.status_code == 303
    with SessionLocal() as db:
        application = db.get(models.Application, application.id)
        event = db.scalar(select(models.ApplicationEvent).where(models.ApplicationEvent.application_id == application.id))
        assert application.status == "INTERVIEW" and event.event_type == "STATUS_CHANGED"


def test_ui_exports_full_run_and_verified_shortlist(client):
    with SessionLocal() as db:
        _, run, _ = _seed_job(db); run_id = run.id
    full = client.get(f"/ui/runs/{run_id}/export.csv")
    shortlist = client.get(f"/ui/runs/{run_id}/shortlist.csv")
    assert full.status_code == shortlist.status_code == 200
    assert "Backend Engineer II" in full.text
    assert "VERIFIED_SHORTLIST" in shortlist.text
    assert "attachment;" in shortlist.headers["content-disposition"]


def test_ui_complete_run_is_durably_queued_and_deduplicated(client):
    first = client.post("/ui/crawl", content="max_companies=8",
        headers={"Content-Type": "application/x-www-form-urlencoded"}, follow_redirects=False)
    second = client.post("/ui/crawl", content="max_companies=25",
        headers={"Content-Type": "application/x-www-form-urlencoded"}, follow_redirects=False)
    assert first.status_code == second.status_code == 303
    with SessionLocal() as db:
        jobs = db.scalars(select(models.OperationJob)).all()
        assert len(jobs) == 1
        assert jobs[0].status == "QUEUED" and jobs[0].payload_json == {"max_companies": 8}


def test_discovery_promotion_creates_unverified_job_and_durable_verification(client):
    with SessionLocal() as db:
        company = models.Company(name="Promotion Example", company_key="promotion-example")
        candidate = models.DiscoveredCandidate(discovered_url="https://jobs.example.com/123",
            normalized_url="https://jobs.example.com/123", discovered_title="Backend Engineer II",
            discovered_company="Promotion Example", first_seen_at=NOW, last_seen_at=NOW)
        db.add_all((company, candidate)); db.commit(); company_id, candidate_id = company.id, candidate.id
    response = client.post(f"/ui/discovery/{candidate_id}/promote", content=(
        f"company_id={company_id}&ats_provider=custom&requisition_id=REQ-123&"
        "canonical_url=https%3A%2F%2Fjobs.example.com%2F123&title=Backend+Engineer+II&"
        "location=Pune%2C+India&india_eligibility=VERIFIED_INDIA&"
        "evidence=Official+company+page+and+exact+India+location"),
        headers={"Content-Type": "application/x-www-form-urlencoded"}, follow_redirects=False)
    assert response.status_code == 303
    with SessionLocal() as db:
        candidate = db.get(models.DiscoveredCandidate, candidate_id)
        job = db.get(models.Job, candidate.promoted_job_id)
        operation = db.scalar(select(models.OperationJob).where(models.OperationJob.operation_type == "VERIFY_JOB"))
        assert candidate.disposition == "PROMOTED"
        assert job.current_status == "UNVERIFIED" and job.current_application_available is False
        assert operation.status == "QUEUED" and operation.payload_json == {"job_id": str(job.id)}


def test_review_workspace_persists_structured_stakeholder_assessment(client):
    with SessionLocal() as db:
        _, _, job = _seed_job(db); job_id = job.id
    response = client.post(f"/ui/jobs/{job_id}/review", content=(
        "engineering_match=88&stack_match=64&transition_value=91&opportunity_quality=82&"
        "interview_probability=45&decision=REFERRAL_FIRST&priority=P1&matches=API+ownership%0APostgreSQL&"
        "gaps=learnable%3A+Spring+depth%0Aminor%3A+cloud+vendor&ats_risks=Exact+stack+screen&"
        "rationale=Strong+engineering+match&next_action=Request+referral&next_action_at=2026-08-28T10%3A30"),
        headers={"Content-Type": "application/x-www-form-urlencoded"}, follow_redirects=False)
    assert response.status_code == 303
    with SessionLocal() as db:
        review = db.scalar(select(models.JobReview).where(models.JobReview.job_id == job_id))
        assert (review.engineering_match, review.stack_match, review.transition_value) == (88, 64, 91)
        assert review.decision == "REFERRAL_FIRST" and review.priority == "P1"
        assert review.gaps == ["learnable: Spring depth", "minor: cloud vendor"]


def test_review_rejects_unclassified_gaps(client):
    with SessionLocal() as db:
        _, _, job = _seed_job(db); job_id = job.id
    response = client.post(f"/ui/jobs/{job_id}/review", content="gaps=Needs+Java&decision=RESEARCH&priority=P2",
        headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert response.status_code == 422


def test_resume_application_and_timeline_workflow(client):
    with SessionLocal() as db:
        _, _, job = _seed_job(db); job_id = job.id
    assert client.post("/ui/resumes", content="name=Backend+v1&target=Product+backend&notes=Primary",
        headers={"Content-Type": "application/x-www-form-urlencoded"}, follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        resume = db.scalar(select(models.ResumeVersion)); resume_id = resume.id
    response = client.post(f"/ui/jobs/{job_id}/applications",
        content=f"method=DIRECT&resume_version_id={resume_id}&notes=Tailored",
        headers={"Content-Type": "application/x-www-form-urlencoded"}, follow_redirects=False)
    assert response.status_code == 303
    with SessionLocal() as db:
        application = db.scalar(select(models.Application)); application_id = application.id
        assert application.resume_version_id == resume_id
    detail = client.get(f"/ui/applications/{application_id}")
    assert detail.status_code == 200 and "Backend Engineer II" in detail.text and "UI Example" in detail.text
    event = client.post(f"/ui/applications/{application_id}/events", content="event_type=FOLLOW_UP&details=Sent+note",
        headers={"Content-Type": "application/x-www-form-urlencoded"}, follow_redirects=False)
    assert event.status_code == 303

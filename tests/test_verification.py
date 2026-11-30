import httpx
import pytest
from datetime import datetime, timezone

from job_intelligence import models
from job_intelligence.crawler.verification import plausible_job_ids_for_run, verify_exact_job
from job_intelligence.db import SessionLocal
NOW = datetime(2026, 8, 26, tzinfo=timezone.utc)


@pytest.fixture
def anyio_backend(): return "asyncio"


def create_job(db):
    company = models.Company(name="Verify Example"); db.add(company); db.flush()
    job = models.Job(company_id=company.id, ats_provider="greenhouse", external_requisition_id="12345",
        canonical_url="https://jobs.example/12345", title="Backend Engineer II", location_text="Pune, India",
        work_mode="UNKNOWN", india_eligibility="VERIFIED_INDIA", employment_type="FULL_TIME",
        first_seen_at=NOW, last_seen_at=NOW, current_status="OPEN", current_application_available=True)
    db.add(job); db.commit(); return job


@pytest.mark.anyio
async def test_exact_gate_requires_req_title_apply_and_india():
    with SessionLocal() as db:
        job = create_job(db)
        run = models.CrawlRun(started_at=NOW, finished_at=NOW, status="COMPLETED", metrics_json={})
        db.add(run); db.commit()
        job.current_status = "UNVERIFIED"; db.commit()
        body = "12345 Backend Engineer II Apply for this role"
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=body))) as client:
            result = await verify_exact_job(db, client, job.id, crawl_run_id=run.id)
        assert result.status == "PASS" and result.application_available
        assert result.crawl_run_id == run.id
        assert job.current_status == "OPEN"


@pytest.mark.anyio
async def test_redirect_to_careers_is_unverifiable_not_closed():
    with SessionLocal() as db:
        job = create_job(db)
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(302, headers={"Location": "https://jobs.example/careers"}))) as client:
            result = await verify_exact_job(db, client, job.id)
        assert result.status == "TECHNICALLY_UNVERIFIABLE"
        assert result.failure_class == "REDIRECT_TO_GENERIC_CAREERS"
        assert job.current_status == "CLOSED"
        assert job.current_application_available


@pytest.mark.anyio
async def test_exact_page_without_application_marks_application_unavailable():
    with SessionLocal() as db:
        job = create_job(db)
        body = "12345 Backend Engineer II role details"
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=body))) as client:
            result = await verify_exact_job(db, client, job.id)
        db.refresh(job)
        assert result.status == "FAIL"
        assert result.failure_class == "EXACT_REQUISITION_GATE_FAILED"
        assert not result.application_available
        assert not job.current_application_available


@pytest.mark.anyio
async def test_nonexistent_exact_requisition_is_terminal_but_retains_job_history():
    with SessionLocal() as db:
        job = create_job(db)
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(404))) as client:
            result = await verify_exact_job(db, client, job.id)
        db.refresh(job)
        assert result.status == "FAIL"
        assert result.failure_class == "EXPLICIT_TERMINAL"
        assert job.current_status == "OPEN"
        assert not job.current_application_available


@pytest.mark.anyio
async def test_javascript_shell_is_unverifiable_and_does_not_remove_known_application():
    with SessionLocal() as db:
        job = create_job(db)
        body = '<html><div id="root"></div><noscript>Please enable JavaScript</noscript></html>'
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=body))) as client:
            result = await verify_exact_job(db, client, job.id)
        db.refresh(job)
        assert result.status == "TECHNICALLY_UNVERIFIABLE"
        assert result.failure_class == "JAVASCRIPT_REQUIRED"
        assert job.current_application_available


def test_verify_run_selection_uses_complete_cheap_triage_gate():
    with SessionLocal() as db:
        company = models.Company(name="Selection Example")
        run = models.CrawlRun(started_at=NOW, finished_at=NOW, status="COMPLETED", metrics_json={})
        db.add_all((company, run)); db.flush()
        plausible = models.Job(company_id=company.id, ats_provider="greenhouse", external_requisition_id="1",
            canonical_url="https://jobs.example/1", title="Backend Engineer II", work_mode="UNKNOWN",
            india_eligibility="VERIFIED_INDIA", employment_type="FULL_TIME", first_seen_at=NOW,
            last_seen_at=NOW, current_status="OPEN", current_application_available=True)
        excluded = models.Job(company_id=company.id, ats_provider="greenhouse", external_requisition_id="2",
            canonical_url="https://jobs.example/2", title="Frontend Engineer", work_mode="UNKNOWN",
            india_eligibility="VERIFIED_INDIA", employment_type="FULL_TIME", first_seen_at=NOW,
            last_seen_at=NOW, current_status="OPEN", current_application_available=True)
        db.add_all((plausible, excluded)); db.flush()
        for job, title in ((plausible, "Backend Engineer II"), (excluded, "Frontend Engineer")):
            db.add(models.RawJobObservation(crawl_run_id=run.id, company_id=company.id, job_id=job.id,
                source_channel="ATS_API", source_url=job.canonical_url, ats_provider="greenhouse",
                external_requisition_id=job.external_requisition_id, title_raw=title, location_raw="Pune, India",
                description_raw="", observed_at=NOW, application_url=job.canonical_url,
                raw_payload={}, content_hash=job.external_requisition_id * 64))
        db.commit()
        assert plausible_job_ids_for_run(db, run.id) == [plausible.id]

import httpx
import pytest
from datetime import datetime, timezone
from sqlalchemy import select

from job_intelligence import models
from job_intelligence.crawler.google_sync import GoogleSheetsStaging
from job_intelligence.db import SessionLocal


@pytest.fixture
def anyio_backend(): return "asyncio"


@pytest.mark.anyio
async def test_imports_existing_staging_company_queue_in_place():
    calls = 0
    async def handler(request):
        nonlocal calls; calls += 1
        if calls == 1:
            return httpx.Response(200, json={"values": [["company_key", "company", "canonical_careers_url", "ats_provider", "ats_tenant"],
                ["acme", "Acme", "https://jobs.example/acme", "greenhouse", "acme"]]})
        return httpx.Response(200, json={"values": [["company_key", "company", "canonical_careers_url", "ats_provider", "priority"],
            ["acme", "Acme", "https://jobs.example/acme", "greenhouse", "HIGH"]]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        staging = GoogleSheetsStaging(client, "sheet", "token")
        with SessionLocal() as db: result = await staging.import_company_queue(db)
    with SessionLocal() as db:
        company = db.scalar(select(models.Company).where(models.Company.company_key == "acme"))
        queue = db.scalar(select(models.CrawlQueueItem).where(models.CrawlQueueItem.company_id == company.id))
        assert result == {"companies": 1, "queue_items": 1}
        assert queue.ats_tenant == "acme" and queue.priority == 300


@pytest.mark.anyio
async def test_export_replay_skips_existing_run_and_result_keys():
    now = datetime(2026, 8, 27, tzinfo=timezone.utc)
    with SessionLocal() as db:
        company = models.Company(name="Acme", company_key="acme")
        run = models.CrawlRun(started_at=now, finished_at=now, status="COMPLETED", metrics_json={"raw_occurrences": 1})
        db.add_all((company, run)); db.flush()
        job = models.Job(company_id=company.id, ats_provider="greenhouse", external_requisition_id="123",
            canonical_url="https://jobs.example/123", title="Backend Engineer", work_mode="UNKNOWN",
            india_eligibility="VERIFIED_INDIA", employment_type="FULL_TIME", first_seen_at=now,
            last_seen_at=now, current_status="OPEN", current_application_available=True)
        db.add(job); db.flush()
        db.add(models.RawJobObservation(crawl_run_id=run.id, company_id=company.id, job_id=job.id,
            source_channel="ATS_API", source_url=job.canonical_url, ats_provider="greenhouse",
            external_requisition_id="123", title_raw=job.title, location_raw="India", description_raw="Backend",
            observed_at=now, application_url=job.canonical_url, raw_payload={}, content_hash="b" * 64))
        db.commit(); run_id = str(run.id)

    posts = []
    async def handler(request):
        if request.method == "POST":
            posts.append(request)
            return httpx.Response(200, json={})
        if "ScanRuns" in str(request.url):
            return httpx.Response(200, json={"values": [["scan_id"], [run_id]]})
        return httpx.Response(200, json={"values": [
            ["scan_id", "time", "url", "title", "company", "job_key"],
            [run_id, "", "", "", "", "acme|greenhouse|123"],
        ]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        staging = GoogleSheetsStaging(client, "sheet", "token")
        with SessionLocal() as db:
            result = await staging.export_run(db, __import__("uuid").UUID(run_id))
    assert result == {"scan_runs": 0, "scan_results": 0}
    assert posts == []


@pytest.mark.anyio
async def test_import_skips_unsourced_or_unsupported_tenant_without_creating_company():
    calls = 0
    async def handler(request):
        nonlocal calls; calls += 1
        if calls == 1:
            return httpx.Response(200, json={"values": [["company_key", "company", "ats_provider", "ats_tenant"],
                ["guessed", "Guessed", "unknown", "guessed"]]})
        return httpx.Response(200, json={"values": [["company_key", "company", "ats_provider"],
            ["guessed", "Guessed", "unknown"]]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        staging = GoogleSheetsStaging(client, "sheet", "token")
        with SessionLocal() as db:
            result = await staging.import_company_queue(db)
            company = db.scalar(select(models.Company).where(models.Company.company_key == "guessed"))
    assert result == {"companies": 0, "queue_items": 0}
    assert company is None

import httpx
import pytest
from sqlalchemy import func, select

from job_intelligence import models
from job_intelligence.crawler.runner import CrawlRunner
from job_intelligence.db import SessionLocal


@pytest.fixture
def anyio_backend(): return "asyncio"


@pytest.mark.anyio
async def test_runner_claims_ingests_checkpoints_and_accounts_exactly():
    with SessionLocal() as db:
        company = models.Company(name="Runner Example")
        db.add(company); db.flush()
        queue = models.CrawlQueueItem(company_id=company.id, ats_provider="greenhouse", ats_tenant="runner-example",
            priority=100, status="PENDING", cursor_state={})
        db.add(queue); db.commit(); queue_id = queue.id

    payload = {"jobs": [{"id": i, "title": "Software Engineer II, Backend",
        "absolute_url": f"https://job-boards.greenhouse.io/runner-example/jobs/{i}",
        "location": {"name": "Pune, India"}, "content": "APIs and PostgreSQL",
        "updated_at": "2026-08-26T08:00:00Z"} for i in range(1, 4)]}
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=payload))) as client:
        run_id = await CrawlRunner(SessionLocal, client, concurrency=2, page_size=2).run(max_companies=1)

    with SessionLocal() as db:
        run = db.get(models.CrawlRun, run_id)
        queue = db.get(models.CrawlQueueItem, queue_id)
        attempt = db.scalar(select(models.CrawlAttempt).where(models.CrawlAttempt.crawl_run_id == run_id))
        assert run.status == "COMPLETED"
        assert run.metrics_json["raw_occurrences"] == 3
        assert run.metrics_json["new_jobs"] == 3
        assert run.metrics_json["requests"] == 2
        assert run.metrics_json["latency_ms_max"] >= run.metrics_json["latency_ms_p99"]
        assert run.metrics_json["latency_ms_p99"] >= run.metrics_json["latency_ms_p50"]
        assert run.metrics_json["latency_ms_total"] >= run.metrics_json["latency_ms_max"]
        assert queue.status == "SCANNED" and queue.cursor_state == {}
        assert attempt.status == "COMPLETED" and attempt.pages_completed == 2
        assert db.scalar(select(func.count()).select_from(models.RawJobObservation)) == 3

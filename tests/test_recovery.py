from datetime import datetime, timedelta, timezone

from job_intelligence import models
from job_intelligence.crawler.recovery import recover_abandoned
from job_intelligence.db import SessionLocal


def test_abandoned_run_and_expired_lease_recover_without_losing_cursor():
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        company = models.Company(name="Recovery Example"); db.add(company); db.flush()
        run = models.CrawlRun(started_at=now - timedelta(hours=2), status="RUNNING", metrics_json={}); db.add(run); db.flush()
        queue = models.CrawlQueueItem(company_id=company.id, ats_provider="greenhouse", ats_tenant="recovery",
            status="IN_PROGRESS", priority=1, cursor_state={"offset": 400}, lease_owner="dead-worker",
            lease_expires_at=now - timedelta(minutes=10)); db.add(queue); db.flush()
        attempt = models.CrawlAttempt(crawl_run_id=run.id, queue_item_id=queue.id,
            started_at=now - timedelta(hours=2), status="RUNNING"); db.add(attempt); db.commit()
        result = recover_abandoned(db, now=now)
        assert result == {"runs": 1, "attempts": 1, "leases": 1}
        assert queue.status == "BLOCKED_RETRY" and queue.cursor_state == {"offset": 400}
        assert run.status == "FAILED" and attempt.failure_class == "ABANDONED_WORKER"

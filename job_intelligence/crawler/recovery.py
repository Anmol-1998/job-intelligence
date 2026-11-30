from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from job_intelligence import models


def recover_abandoned(db: Session, *, older_than_minutes: int = 30,
                      now: datetime | None = None) -> dict[str, int]:
    now = now or datetime.now(timezone.utc); cutoff = now - timedelta(minutes=older_than_minutes)
    runs = db.scalars(select(models.CrawlRun).where(models.CrawlRun.status == "RUNNING",
        models.CrawlRun.started_at < cutoff).with_for_update()).all()
    attempts = db.scalars(select(models.CrawlAttempt).where(models.CrawlAttempt.status == "RUNNING",
        models.CrawlAttempt.started_at < cutoff).with_for_update()).all()
    leases = db.scalars(select(models.CrawlQueueItem).where(models.CrawlQueueItem.status == "IN_PROGRESS",
        models.CrawlQueueItem.lease_expires_at < now).with_for_update()).all()
    for run in runs: run.status, run.finished_at = "FAILED", now
    for attempt in attempts:
        attempt.status, attempt.finished_at = "FAILED", now
        attempt.failure_class, attempt.error_message = "ABANDONED_WORKER", "Recovered after worker heartbeat/lease expired"
    for item in leases:
        item.status, item.lease_owner, item.lease_expires_at = "BLOCKED_RETRY", None, None
        item.next_scan_after, item.last_result = now, "ABANDONED_WORKER"
    db.commit(); return {"runs": len(runs), "attempts": len(attempts), "leases": len(leases)}

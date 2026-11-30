import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from job_intelligence import models


def reconcile_complete_board(db: Session, *, crawl_run_id: uuid.UUID, company_id: uuid.UUID,
                             ats_provider: str, observed_at: datetime | None = None) -> dict[str, int]:
    observed_at = observed_at or datetime.now(timezone.utc)
    seen_ids = set(db.scalars(select(models.RawJobObservation.job_id).where(
        models.RawJobObservation.crawl_run_id == crawl_run_id,
        models.RawJobObservation.company_id == company_id,
        models.RawJobObservation.ats_provider == ats_provider)).all())
    jobs = db.scalars(select(models.Job).where(models.Job.company_id == company_id,
        models.Job.ats_provider == ats_provider,
        models.Job.current_status.in_(["OPEN", "DISAPPEARED"])).with_for_update()).all()
    counts = {"disappeared_jobs": 0, "closed_jobs": 0}
    for job in jobs:
        if job.id in seen_ids:
            job.consecutive_missing_complete_scans = 0
            continue
        job.consecutive_missing_complete_scans += 1
        event = "CLOSED" if job.consecutive_missing_complete_scans >= 2 else "DISAPPEARED"
        job.current_status = event
        job.current_application_available = False
        db.add(models.JobStateEvent(job_id=job.id, crawl_run_id=crawl_run_id, event_type=event,
            occurred_at=observed_at, reason="Absent from authoritative complete board scan"))
        counts[f"{event.casefold()}_jobs"] += 1
    db.commit()
    return counts

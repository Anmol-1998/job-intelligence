from datetime import datetime, timezone

from job_intelligence import models
from job_intelligence.crawler.reconciliation import reconcile_complete_board
from job_intelligence.db import SessionLocal

NOW = datetime(2026, 8, 26, tzinfo=timezone.utc)


def make_run(db):
    run = models.CrawlRun(started_at=NOW, status="RUNNING", metrics_json={}); db.add(run); db.commit(); return run


def test_requires_two_authoritative_complete_absences_to_close():
    with SessionLocal() as db:
        company = models.Company(name="Closure Example")
        db.add(company); db.flush()
        job = models.Job(company_id=company.id, ats_provider="greenhouse", external_requisition_id="99",
            canonical_url="https://job-boards.greenhouse.io/example/jobs/99", title="Backend Engineer",
            work_mode="UNKNOWN", india_eligibility="VERIFIED_INDIA", employment_type="FULL_TIME",
            first_seen_at=NOW, last_seen_at=NOW, current_status="OPEN", current_application_available=True)
        db.add(job); db.commit()
        first = reconcile_complete_board(db, crawl_run_id=make_run(db).id, company_id=company.id, ats_provider="greenhouse", observed_at=NOW)
        assert first == {"disappeared_jobs": 1, "closed_jobs": 0}
        assert job.current_status == "DISAPPEARED"
        second = reconcile_complete_board(db, crawl_run_id=make_run(db).id, company_id=company.id, ats_provider="greenhouse", observed_at=NOW)
        assert second == {"disappeared_jobs": 0, "closed_jobs": 1}
        assert job.current_status == "CLOSED"

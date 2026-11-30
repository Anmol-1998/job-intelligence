from datetime import datetime, timezone
from dataclasses import replace

from sqlalchemy import func, select

from job_intelligence import models
from job_intelligence.crawler.ingestion import ingest_observation, ingest_page
from job_intelligence.crawler.types import RawJob
from job_intelligence.db import SessionLocal


NOW = datetime(2026, 8, 26, 8, 0, tzinfo=timezone.utc)


def raw(description: str = "Backend APIs and PostgreSQL", location: str = "India Remote") -> RawJob:
    return RawJob(ats_provider="greenhouse", external_requisition_id="5856393",
        source_url="https://job-boards.greenhouse.io/example/jobs/5856393",
        application_url="https://job-boards.greenhouse.io/example/jobs/5856393",
        title="Software Engineer, Backend", location=location, description=description,
        posted_at=None, updated_at=NOW, raw_payload={"id": 5856393, "content": description})


def create_run(db):
    run = models.CrawlRun(started_at=NOW, status="RUNNING", metrics_json={})
    db.add(run)
    db.commit()
    return run


def test_atomic_ingestion_is_idempotent_per_run_and_preserves_raw_history():
    with SessionLocal() as db:
        company = models.Company(name="Example India", canonical_domain="example.com")
        db.add(company)
        db.commit()
        first_run = create_run(db)
        job, event = ingest_observation(db, crawl_run_id=first_run.id, company_id=company.id, raw_job=raw(), observed_at=NOW)
        same_job, duplicate_event = ingest_observation(db, crawl_run_id=first_run.id, company_id=company.id, raw_job=raw(), observed_at=NOW)
        second_run = create_run(db)
        changed_job, changed_event = ingest_observation(db, crawl_run_id=second_run.id, company_id=company.id,
            raw_job=raw("Changed backend description"), observed_at=NOW)

        assert event == "NEW"
        assert duplicate_event == "STILL_OPEN"
        assert changed_event == "CHANGED"
        assert job.id == same_job.id == changed_job.id
        assert db.scalar(select(func.count()).select_from(models.RawJobObservation)) == 2
        assert db.scalar(select(func.count()).select_from(models.JobSnapshot)) == 2
        assert db.scalar(select(func.count()).select_from(models.JobStateEvent)) == 2


def test_explicit_us_remote_is_not_india_eligible():
    with SessionLocal() as db:
        company = models.Company(name="US Example")
        db.add(company)
        db.commit()
        run = create_run(db)
        job, _ = ingest_observation(db, crawl_run_id=run.id, company_id=company.id,
            raw_job=raw(location="Remote - United States"), observed_at=NOW)
        assert job.india_eligibility == "NOT_INDIA_ELIGIBLE"
        assert job.country_code is None


def test_page_batch_commits_all_observations_together():
    with SessionLocal() as db:
        company = models.Company(name="Batch Example"); db.add(company); db.commit()
        run = create_run(db)
        jobs = tuple(replace(raw(), external_requisition_id=str(i),
            source_url=f"https://job-boards.greenhouse.io/example/jobs/{i}",
            application_url=f"https://job-boards.greenhouse.io/example/jobs/{i}") for i in range(3))
        results = ingest_page(db, crawl_run_id=run.id, company_id=company.id, raw_jobs=jobs, observed_at=NOW)
        assert [event for _, event in results] == ["NEW", "NEW", "NEW"]


def test_changed_location_creates_snapshot_and_changed_event():
    with SessionLocal() as db:
        company = models.Company(name="Location Change Example"); db.add(company); db.commit()
        first_run = create_run(db)
        job, _ = ingest_observation(db, crawl_run_id=first_run.id, company_id=company.id,
            raw_job=raw(location="Pune, India"), observed_at=NOW)
        second_run = create_run(db)
        changed_job, event = ingest_observation(db, crawl_run_id=second_run.id, company_id=company.id,
            raw_job=raw(location="Bengaluru, India"), observed_at=NOW)
        assert changed_job.id == job.id
        assert event == "CHANGED"
        assert changed_job.location_text == "Bengaluru, India"
        assert db.scalar(select(func.count()).select_from(models.JobSnapshot)) == 2

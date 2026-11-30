import csv
from datetime import datetime, timedelta, timezone

from job_intelligence import models
from job_intelligence.crawler.export import export_verified_shortlist
from job_intelligence.db import SessionLocal


NOW = datetime(2026, 8, 27, tzinfo=timezone.utc)


def test_verified_shortlist_requires_latest_attempt_to_pass(tmp_path):
    with SessionLocal() as db:
        company = models.Company(name="Shortlist Example", company_key="shortlist-example")
        run = models.CrawlRun(started_at=NOW, finished_at=NOW, status="COMPLETED", metrics_json={})
        db.add_all((company, run)); db.flush()
        job = models.Job(company_id=company.id, ats_provider="greenhouse", external_requisition_id="123",
            canonical_url="https://jobs.example/123", title="Backend Engineer II", location_text="India",
            work_mode="UNKNOWN", india_eligibility="VERIFIED_INDIA", employment_type="FULL_TIME",
            first_seen_at=NOW, last_seen_at=NOW, current_status="OPEN", current_application_available=False)
        db.add(job); db.flush()
        db.add(models.RawJobObservation(crawl_run_id=run.id, company_id=company.id, job_id=job.id,
            source_channel="ATS_API", source_url=job.canonical_url, ats_provider="greenhouse",
            external_requisition_id="123", title_raw=job.title, location_raw="India", description_raw="Backend",
            observed_at=NOW, application_url=job.canonical_url, raw_payload={}, content_hash="a" * 64))
        db.add_all((
            models.VerificationAttempt(job_id=job.id, verified_at=NOW, status="PASS", http_status=200,
                resolved_url=job.canonical_url, exact_requisition_present=True, application_available=True,
                india_eligibility="VERIFIED_INDIA", evidence={}),
            models.VerificationAttempt(job_id=job.id, verified_at=NOW + timedelta(seconds=1), status="FAIL", http_status=200,
                resolved_url=job.canonical_url, exact_requisition_present=True, application_available=False,
                india_eligibility="VERIFIED_INDIA", failure_class="EXACT_REQUISITION_GATE_FAILED", evidence={}),
        ))
        db.commit()
        destination = tmp_path / "shortlist.csv"
        assert export_verified_shortlist(db, run.id, destination) == 0

        latest = db.query(models.VerificationAttempt).order_by(models.VerificationAttempt.verified_at.desc()).first()
        latest.status = "PASS"; latest.application_available = True; latest.failure_class = None
        db.commit()
        assert export_verified_shortlist(db, run.id, destination) == 1

    with destination.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["result_code"] == "VERIFIED_SHORTLIST"
    assert rows[0]["job_key"] == "shortlist-example|greenhouse|123"


def test_verified_shortlist_excludes_verified_but_non_target_title(tmp_path):
    with SessionLocal() as db:
        company = models.Company(name="Frontend Example", company_key="frontend-example")
        run = models.CrawlRun(started_at=NOW, finished_at=NOW, status="COMPLETED", metrics_json={})
        db.add_all((company, run)); db.flush()
        job = models.Job(company_id=company.id, ats_provider="greenhouse", external_requisition_id="456",
            canonical_url="https://jobs.example/456", title="Frontend Engineer", location_text="India",
            work_mode="UNKNOWN", india_eligibility="VERIFIED_INDIA", employment_type="FULL_TIME",
            first_seen_at=NOW, last_seen_at=NOW, current_status="OPEN", current_application_available=True)
        db.add(job); db.flush()
        db.add(models.RawJobObservation(crawl_run_id=run.id, company_id=company.id, job_id=job.id,
            source_channel="ATS_API", source_url=job.canonical_url, ats_provider="greenhouse",
            external_requisition_id="456", title_raw=job.title, location_raw="India", description_raw="Frontend",
            observed_at=NOW, application_url=job.canonical_url, raw_payload={}, content_hash="c" * 64))
        db.add(models.VerificationAttempt(job_id=job.id, verified_at=NOW, status="PASS", http_status=200,
            resolved_url=job.canonical_url, exact_requisition_present=True, application_available=True,
            india_eligibility="VERIFIED_INDIA", evidence={}))
        db.commit()
        assert export_verified_shortlist(db, run.id, tmp_path / "shortlist.csv") == 0

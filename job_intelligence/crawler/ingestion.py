import hashlib
import json
import uuid
import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session
from urllib.parse import urlsplit

from job_intelligence import models
from job_intelligence.crawler.types import RawJob
from job_intelligence.service import find_job, normalize_url


def content_hash(job: RawJob) -> str:
    material = {"title": job.title, "location": job.location, "description": job.description,
                "application_url": normalize_url(job.application_url)}
    return hashlib.sha256(json.dumps(material, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def india_eligibility(location: str | None) -> tuple[str, str | None, str]:
    value = (location or "").casefold()
    india = bool(re.search(r"\b(?:india|bengaluru|bangalore|hyderabad|pune|mumbai|chennai|gurugram|gurgaon|noida)\b", value))
    remote = "remote" in value
    if india and remote:
        return "VERIFIED_INDIA_REMOTE", "IN", "REMOTE"
    if india:
        return "VERIFIED_INDIA", "IN", "UNKNOWN"
    if any(term in value for term in ("united states", "usa", "canada", "united kingdom", "london", "singapore")):
        return "NOT_INDIA_ELIGIBLE", None, "REMOTE" if remote else "UNKNOWN"
    return "UNVERIFIED", None, "REMOTE" if remote else "UNKNOWN"


def ingest_observation(db: Session, *, crawl_run_id: uuid.UUID, company_id: uuid.UUID,
                       raw_job: RawJob, observed_at: datetime | None = None,
                       commit: bool = True) -> tuple[models.Job, str]:
    """Atomically persist raw fact, canonical state, snapshot, and transition."""
    observed_at = observed_at or datetime.now(timezone.utc)
    digest = content_hash(raw_job)
    canonical_url = normalize_url(raw_job.source_url)
    try:
        with db.begin_nested():
            existing_observation = db.scalar(select(models.RawJobObservation).where(
                models.RawJobObservation.crawl_run_id == crawl_run_id,
                models.RawJobObservation.company_id == company_id,
                models.RawJobObservation.ats_provider == raw_job.ats_provider,
                models.RawJobObservation.external_requisition_id == raw_job.external_requisition_id,
            ))
            if existing_observation:
                job = db.get(models.Job, existing_observation.job_id)
                assert job is not None
                return job, "STILL_OPEN"

            job = find_job(db, company_id, raw_job.ats_provider, raw_job.external_requisition_id, canonical_url)
            previous = None
            if job is None:
                eligibility, country, work_mode = india_eligibility(raw_job.location)
                job = models.Job(company_id=company_id, ats_provider=raw_job.ats_provider,
                    external_requisition_id=raw_job.external_requisition_id, canonical_url=canonical_url,
                    title=raw_job.title, location_text=raw_job.location, country_code=country,
                    work_mode=work_mode, india_eligibility=eligibility, employment_type="UNKNOWN",
                    first_seen_at=observed_at, last_seen_at=observed_at, posted_at=raw_job.posted_at,
                    updated_at_source=raw_job.updated_at, current_status="OPEN", current_application_available=True)
                db.add(job)
                db.flush()
                event = "NEW"
            else:
                previous = db.scalar(select(models.JobSnapshot.content_hash).where(
                    models.JobSnapshot.job_id == job.id).order_by(models.JobSnapshot.captured_at.desc()).limit(1))
                event = "CHANGED" if previous != digest else "STILL_OPEN"
                eligibility, country, work_mode = india_eligibility(raw_job.location)
                job.title, job.location_text, job.canonical_url = raw_job.title, raw_job.location, canonical_url
                job.country_code, job.work_mode, job.india_eligibility = country, work_mode, eligibility
                job.updated_at_source, job.last_seen_at = raw_job.updated_at, observed_at
                if raw_job.posted_at is not None: job.posted_at = raw_job.posted_at
                job.current_status, job.current_application_available = "OPEN", True
                job.consecutive_missing_complete_scans = 0

            observation = models.RawJobObservation(crawl_run_id=crawl_run_id, company_id=company_id,
                job_id=job.id, source_channel="OFFICIAL_ATS", source_url=canonical_url,
                ats_provider=raw_job.ats_provider, external_requisition_id=raw_job.external_requisition_id,
                title_raw=raw_job.title, location_raw=raw_job.location, description_raw=raw_job.description,
                posted_at=raw_job.posted_at, observed_at=observed_at, application_url=normalize_url(raw_job.application_url),
                raw_payload=raw_job.raw_payload, content_hash=digest)
            db.add(observation)
            db.add(models.DiscoverySourceOccurrence(crawl_run_id=crawl_run_id, job_id=job.id,
                channel="OFFICIAL_ATS", source_url=canonical_url, discovered_at=observed_at,
                official_url_resolved=True, exact_req_verified=True))
            if previous != digest:
                db.add(models.JobSnapshot(job_id=job.id, captured_at=observed_at, source_url=canonical_url,
                    source_host=urlsplit(canonical_url).netloc, title=raw_job.title, location_text=raw_job.location,
                    description_text=raw_job.description, apply_available=True, india_eligibility=job.india_eligibility,
                    content_hash=digest, raw_payload=raw_job.raw_payload))
            db.add(models.JobStateEvent(job_id=job.id, crawl_run_id=crawl_run_id, event_type=event,
                occurred_at=observed_at, previous_content_hash=previous, content_hash=digest))
        if commit: db.commit()
        else: db.flush()
        return job, event
    except Exception:
        db.rollback()
        raise


def ingest_page(db: Session, *, crawl_run_id: uuid.UUID, company_id: uuid.UUID,
                raw_jobs: tuple[RawJob, ...], observed_at: datetime | None = None,
                commit: bool = True) -> list[tuple[models.Job, str]]:
    """Persist one fetched page in a single transaction; any row failure rolls back the page."""
    try:
        results = [ingest_observation(db, crawl_run_id=crawl_run_id, company_id=company_id,
            raw_job=raw_job, observed_at=observed_at, commit=False) for raw_job in raw_jobs]
        if commit: db.commit()
        else: db.flush()
        return results
    except Exception:
        db.rollback()
        raise

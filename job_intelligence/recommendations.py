"""One deduplicated selection policy shared by UI, exports and notifications."""
from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import exists, select, or_, and_
from sqlalchemy.orm import aliased

from job_intelligence import models
from job_intelligence.assessment import assess
from job_intelligence.identity import company_display_name, job_identity


def select_recommendations(db, *, run_id=None, maximum=8, per_company=2, excluded_keys=(), now=None):
    now = now or datetime.now(timezone.utc)
    newer = aliased(models.VerificationAttempt)
    attempt = models.VerificationAttempt
    snapshot = (select(models.JobSnapshot.description_text).where(models.JobSnapshot.job_id == models.Job.id)
        .order_by(models.JobSnapshot.captured_at.desc(), models.JobSnapshot.id.desc()).limit(1).correlate(models.Job).scalar_subquery())
    query = (select(models.Job, models.Company, attempt, snapshot.label("description"))
        .join(models.Company, models.Company.id == models.Job.company_id)
        .join(attempt, attempt.job_id == models.Job.id)
        .where(~exists(select(newer.id).where(newer.job_id == attempt.job_id,
            or_(newer.verified_at > attempt.verified_at,
                and_(newer.verified_at == attempt.verified_at, newer.id > attempt.id))))))
    grouped = {}
    for job, company, verification, description in db.execute(query):
        key = job_identity(job.ats_provider, job.canonical_url, job.external_requisition_id or job.canonical_url,
            company.company_key or str(company.id))
        current = grouped.get(key)
        if current is None or (verification.verified_at, str(verification.id)) > (current[2].verified_at, str(current[2].id)):
            grouped[key] = (job, company, verification, description)
    run_keys = None
    if run_id is not None:
        run_keys = {job_identity(obs.ats_provider, obs.source_url, obs.external_requisition_id,
            company.company_key or str(company.id)) for obs, company in db.execute(
                select(models.RawJobObservation, models.Company).join(models.Company,
                    models.Company.id == models.RawJobObservation.company_id).where(models.RawJobObservation.crawl_run_id == run_id))}
    candidates = []
    excluded_keys = set(excluded_keys)
    for key, (job, company, verification, description) in grouped.items():
        if key in excluded_keys or (run_keys is not None and key not in run_keys): continue
        if (job.current_status != "OPEN" or not job.current_application_available or verification.status != "PASS"
            or not verification.exact_requisition_present or not verification.application_available
            or verification.india_eligibility not in ("VERIFIED_INDIA", "VERIFIED_INDIA_REMOTE")
            or verification.verified_at < now - timedelta(hours=24)): continue
        evidence = verification.evidence or {}
        assessment = assess(job.title, job.location_text, evidence.get("description_text") or description or "",
            posted_at=job.posted_at, now=now)
        if assessment["verdict"] != "REVIEW_PRIORITY": continue
        candidates.append({"job": job, "company": company, "attempt": verification, "identity": key,
            "company_name": company_display_name(company.name, job.canonical_url), "assessment": assessment})
    candidates.sort(key=lambda item: (-item["assessment"]["score"],
        -(item["job"].first_seen_at.timestamp()), item["identity"]))
    selected, company_counts = [], Counter()
    for item in candidates:
        employer = item["identity"][0]
        if company_counts[employer] >= per_company: continue
        selected.append(item); company_counts[employer] += 1
        if len(selected) >= maximum: break
    return selected

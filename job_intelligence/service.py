import uuid
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import desc, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from job_intelligence import models, schemas


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def normalize_url(value: str) -> str:
    parts = urlsplit(value.strip())
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not k.lower().startswith("utm_")]
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, urlencode(sorted(query)), ""))


def resolve_company(db: Session, data: schemas.CompanyInput) -> models.Company:
    company = None
    if data.canonical_domain:
        company = db.scalar(select(models.Company).where(func.lower(models.Company.canonical_domain) == data.canonical_domain.lower()))
    if company is None:
        company = db.scalar(select(models.Company).where(func.lower(models.Company.name) == data.name.lower()).limit(1))
    if company is None:
        company = models.Company(name=data.name, canonical_domain=data.canonical_domain, careers_url=data.careers_url)
        db.add(company)
        db.flush()
    return company


def find_job(db: Session, company_id: uuid.UUID | None = None, ats_provider: str | None = None,
             requisition_id: str | None = None, canonical_url: str | None = None) -> models.Job | None:
    exact = None
    if company_id and ats_provider and requisition_id:
        exact = db.scalar(select(models.Job).where(
            models.Job.company_id == company_id,
            func.lower(models.Job.ats_provider) == ats_provider.lower(),
            models.Job.external_requisition_id == requisition_id,
        ))
    by_url = None
    if canonical_url:
        by_url = db.scalar(select(models.Job).where(models.Job.canonical_url == normalize_url(canonical_url)))
    if exact and by_url and exact.id != by_url.id:
        raise ValueError("Identity conflict: requisition and canonical URL belong to different jobs")
    return exact or by_url


def upsert_job(db: Session, request: schemas.JobUpsertRequest) -> schemas.JobUpsertResponse:
    company = resolve_company(db, request.company)
    canonical_url = normalize_url(request.job.canonical_url)
    job = find_job(db, company.id, request.job.ats_provider, request.job.external_requisition_id, canonical_url)
    now = utcnow()
    created = job is None
    changed: list[str] = []
    fields = request.job.model_dump(exclude={"application_available"})
    fields["canonical_url"] = canonical_url
    fields["current_application_available"] = request.job.application_available
    if created:
        job = models.Job(company_id=company.id, first_seen_at=now, last_seen_at=now, **fields)
        db.add(job)
        db.flush()
        changed = sorted(fields)
    else:
        assert job is not None
        if job.company_id != company.id:
            raise ValueError("Canonical URL is already assigned to another company")
        for field, value in fields.items():
            if getattr(job, field) != value:
                setattr(job, field, value)
                changed.append(field)
        job.last_seen_at = now

    snapshot_created = False
    if request.snapshot:
        existing = db.scalar(select(models.JobSnapshot.id).where(
            models.JobSnapshot.job_id == job.id,
            models.JobSnapshot.content_hash == request.snapshot.content_hash.lower(),
        ))
        if existing is None:
            source_url = normalize_url(request.snapshot.source_url or canonical_url)
            source_host = urlsplit(source_url).netloc
            db.add(models.JobSnapshot(
                job_id=job.id,
                captured_at=request.snapshot.captured_at,
                source_url=source_url,
                source_host=source_host,
                title=request.snapshot.title or job.title,
                location_text=request.snapshot.location_text if request.snapshot.location_text is not None else job.location_text,
                description_text=request.snapshot.description_text,
                apply_available=request.snapshot.apply_available,
                india_eligibility=request.snapshot.india_eligibility,
                content_hash=request.snapshot.content_hash.lower(),
                raw_payload=request.snapshot.raw_payload,
            ))
            snapshot_created = True

    candidate = db.scalar(select(models.DiscoveredCandidate).where(models.DiscoveredCandidate.normalized_url == canonical_url))
    if candidate:
        candidate.promoted_job_id = job.id
        candidate.last_seen_at = now
    db.commit()
    return schemas.JobUpsertResponse(job_id=job.id, created=created, snapshot_created=snapshot_created, changed_fields=sorted(changed))


def lookup_job(db: Session, ats_provider: str | None, requisition_id: str | None, canonical_url: str | None) -> dict:
    matches: dict[uuid.UUID, models.Job] = {}
    if ats_provider and requisition_id:
        req_jobs = db.scalars(select(models.Job).where(
            func.lower(models.Job.ats_provider) == ats_provider.lower(),
            models.Job.external_requisition_id == requisition_id,
        )).all()
        for req_job in req_jobs:
            matches[req_job.id] = req_job
    if canonical_url:
        url_job = db.scalar(select(models.Job).where(models.Job.canonical_url == normalize_url(canonical_url)))
        if url_job:
            matches[url_job.id] = url_job
    if len(matches) > 1:
        return {"known": True, "ambiguous": True, "job_id": None,
                "detail": "Provider and requisition ID are not globally unique; include canonical_url"}
    job = next(iter(matches.values()), None)
    if not job:
        candidate = None
        if canonical_url:
            candidate = db.scalar(select(models.DiscoveredCandidate).where(models.DiscoveredCandidate.normalized_url == normalize_url(canonical_url)))
        return {"known": bool(candidate), "candidate_only": bool(candidate), "ambiguous": False, "job_id": None}
    application = db.scalar(select(models.Application).where(models.Application.job_id == job.id).order_by(desc(models.Application.applied_at)).limit(1))
    rejection = db.scalar(select(models.ScanJobResult).where(
        models.ScanJobResult.job_id == job.id,
        models.ScanJobResult.result != "RECOMMENDED",
    ).order_by(desc(models.ScanJobResult.created_at)).limit(1))
    snapshot = db.scalar(select(models.JobSnapshot).where(models.JobSnapshot.job_id == job.id).order_by(desc(models.JobSnapshot.captured_at)).limit(1))
    return {
        "known": True, "candidate_only": False, "ambiguous": False, "job_id": job.id,
        "current_status": job.current_status,
        "application_status": application.status if application else None,
        "last_seen": job.last_seen_at,
        "last_content_hash": snapshot.content_hash if snapshot else None,
        "last_assessment": None,
        "already_applied": application is not None,
        "last_rejection_reason": rejection.reason if rejection else None,
    }


def add_scan_results(db: Session, scan_id: uuid.UUID, request: schemas.ScanResultsRequest) -> dict:
    if db.get(models.ScanRun, scan_id) is None:
        raise LookupError("Scan run not found")
    inserted = 0
    for item in request.results:
        normalized = normalize_url(item.discovered_url)
        candidate = db.scalar(select(models.DiscoveredCandidate).where(models.DiscoveredCandidate.normalized_url == normalized))
        now = utcnow()
        if candidate is None:
            candidate = models.DiscoveredCandidate(
                discovered_url=item.discovered_url, normalized_url=normalized,
                discovered_title=item.discovered_title, discovered_company=item.discovered_company,
                first_seen_at=now, last_seen_at=now, promoted_job_id=item.job_id,
            )
            db.add(candidate)
            db.flush()
        else:
            candidate.last_seen_at = now
            candidate.discovered_title = item.discovered_title or candidate.discovered_title
            candidate.discovered_company = item.discovered_company or candidate.discovered_company
            candidate.promoted_job_id = item.job_id or candidate.promoted_job_id
        db.add(models.ScanJobResult(
            scan_run_id=scan_id, job_id=item.job_id, discovered_candidate_id=candidate.id,
            discovered_url=item.discovered_url, discovered_title=item.discovered_title,
            discovered_company=item.discovered_company, result=item.result, reason=item.reason,
        ))
        inserted += 1
    db.commit()
    return {"inserted": inserted}


def build_context(db: Session) -> dict:
    last_scan = db.scalar(select(models.ScanRun).where(models.ScanRun.finished_at.is_not(None)).order_by(desc(models.ScanRun.finished_at)).limit(1))
    applications = db.execute(select(models.Application, models.Job).join(models.Job).order_by(desc(models.Application.applied_at)).limit(100)).all()
    recent_results = db.execute(select(models.ScanJobResult).order_by(desc(models.ScanJobResult.created_at)).limit(50)).scalars().all()
    open_jobs = db.execute(select(models.Job).where(
        models.Job.current_status == "OPEN", models.Job.current_application_available.is_(True),
        models.Job.india_eligibility.in_(["VERIFIED_INDIA", "VERIFIED_INDIA_REMOTE"]),
    ).order_by(desc(models.Job.last_seen_at)).limit(50)).scalars().all()
    return {
        "last_completed_scan_at": last_scan.finished_at if last_scan else None,
        "already_applied_requisitions": [{"job_id": j.id, "company": j.company.name, "title": j.title,
                                           "ats_provider": j.ats_provider, "requisition_id": j.external_requisition_id,
                                           "status": a.status} for a, j in applications],
        "recent_scan_results": [{"job_id": r.job_id, "url": r.discovered_url, "result": r.result, "reason": r.reason,
                                 "created_at": r.created_at} for r in recent_results],
        "open_interesting_jobs": [{"job_id": j.id, "company": j.company.name, "title": j.title,
                                   "location": j.location_text, "canonical_url": j.canonical_url} for j in open_jobs],
        "known_ghost_or_evergreen_jobs": [],
        "company_response_priors": [],
        "resume_versions": [],
        "candidate_profile_summary": {"positioning": "Backend/Product Software Engineer", "location": "Mumbai, India", "experience_years": "4.5+"},
        "unavailable_until_later_phases": ["assessments", "company_response_priors", "resume_versions", "ghost_evidence"],
    }

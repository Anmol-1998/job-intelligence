import asyncio
import csv
import io
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased

from job_intelligence import models, schemas, service
from job_intelligence.crawler.adapters.base import HostRateLimiter
from job_intelligence.crawler.triage import triage
from job_intelligence.crawler.verification import plausible_job_ids_for_run, verify_exact_job
from job_intelligence.db import SessionLocal, get_db
from job_intelligence.config import get_settings
from job_intelligence.security import (SESSION_COOKIE, create_session, find_user_by_email, hash_password,
    DUMMY_PASSWORD_HASH, require_admin, require_csrf, require_ui_user, validate_public_https_url, verify_password)
from job_intelligence.operations import enqueue_daily_run, enqueue_verify_job
from job_intelligence.recommendations import select_recommendations
from job_intelligence.identity import company_display_name


public_router = APIRouter(include_in_schema=False)
router = APIRouter(include_in_schema=False, dependencies=[Depends(require_ui_user)])
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
templates.env.globals["company_display_name"] = company_display_name
PAGE_SIZE = 50
LOGIN_CSRF_COOKIE = "job_intelligence_login_csrf"


def _context(request: Request, **values) -> dict:
    return {"request": request, "now": datetime.now(timezone.utc), "current_user": request.state.current_user,
        "csrf_token": request.state.csrf_token, **values}


def _user(request: Request) -> models.User:
    return request.state.current_user


def _audit(db: Session, event_type: str, request: Request, actor_id=None, target_id=None, **metadata) -> None:
    metadata["client_ip"] = request.client.host if request.client else None
    db.add(models.SecurityAuditEvent(actor_user_id=actor_id, target_user_id=target_id,
        event_type=event_type, metadata_json=metadata))


def _lines(value: str | None) -> list[str]:
    return [line.strip() for line in (value or "").splitlines() if line.strip()]


def _score(value: str | None) -> int | None:
    if value is None or not value.strip():
        return None
    try:
        number = int(value)
    except ValueError as exc:
        raise HTTPException(422, "Scores must be whole numbers") from exc
    if not 0 <= number <= 100: raise HTTPException(422, "Scores must be between 0 and 100")
    return number


def _gaps(value: str | None) -> list[str]:
    gaps = _lines(value)
    prefixes = ("blocker:", "significant:", "learnable:", "minor:")
    if any(not gap.lower().startswith(prefixes) for gap in gaps):
        raise HTTPException(422, "Each gap must start with blocker:, significant:, learnable:, or minor:")
    return gaps


async def _form(request: Request) -> dict[str, str]:
    body = (await request.body()).decode("utf-8")
    return {key: values[-1] for key, values in parse_qs(body, keep_blank_values=True).items()}


def _latest_verification_query():
    latest = select(models.VerificationAttempt.job_id,
        func.max(models.VerificationAttempt.verified_at).label("verified_at")).group_by(
        models.VerificationAttempt.job_id).subquery()
    attempt = aliased(models.VerificationAttempt)
    return latest, attempt


@public_router.get("/", response_class=HTMLResponse)
def root() -> RedirectResponse:
    return RedirectResponse("/ui", status_code=303)


@public_router.get("/login", response_class=HTMLResponse)
def login_page(request: Request) -> HTMLResponse:
    csrf = secrets.token_urlsafe(24)
    response = templates.TemplateResponse(request=request, name="login.html", context={"request": request, "login_csrf": csrf})
    response.set_cookie(LOGIN_CSRF_COOKIE, csrf, max_age=600, httponly=True,
        secure=get_settings().ui_cookie_secure, samesite="lax", path="/login")
    return response


@public_router.post("/login")
async def login(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await _form(request); email = (form.get("email") or "").strip(); password = form.get("password") or ""
    login_csrf = request.cookies.get(LOGIN_CSRF_COOKIE, "")
    if not login_csrf or not secrets.compare_digest(login_csrf, form.get("csrf_token") or ""):
        raise HTTPException(403, "The sign-in form expired. Refresh and try again.")
    user = find_user_by_email(db, email); now = datetime.now(timezone.utc)
    locked = user is not None and user.locked_until is not None and user.locked_until > now
    password_valid = verify_password(password, user.password_hash if user else DUMMY_PASSWORD_HASH)
    if user is None or locked or not user.is_active or not password_valid:
        if user is not None and not locked:
            user.failed_login_attempts += 1
            if user.failed_login_attempts >= 5:
                user.locked_until, user.failed_login_attempts = now + timedelta(minutes=15), 0
        _audit(db, "LOGIN_FAILED", request, target_id=user.id if user else None, email=email)
        db.commit()
        return templates.TemplateResponse(request=request, name="login.html",
            context={"request": request, "login_csrf": login_csrf,
                "error": "Email or password is incorrect. Try again or contact an administrator."}, status_code=401)
    user.failed_login_attempts, user.locked_until, user.last_login_at = 0, None, now
    _audit(db, "LOGIN_SUCCEEDED", request, actor_id=user.id, target_id=user.id); db.commit()
    token, _ = create_session(user); response = RedirectResponse(
        "/ui/account/password" if user.must_change_password else "/ui", status_code=303)
    response.set_cookie(SESSION_COOKIE, token, max_age=get_settings().ui_session_hours * 3600,
        httponly=True, secure=get_settings().ui_cookie_secure, samesite="lax", path="/")
    response.delete_cookie(LOGIN_CSRF_COOKIE, path="/login")
    return response


@router.post("/logout", dependencies=[Depends(require_csrf)])
def logout(request: Request, db: Session = Depends(get_db)) -> Response:
    user = _user(request); user.session_version += 1
    _audit(db, "LOGOUT", request, actor_id=user.id, target_id=user.id); db.commit()
    response = RedirectResponse("/login", status_code=303); response.delete_cookie(SESSION_COOKIE, path="/")
    return response


@router.get("/ui/account/password", response_class=HTMLResponse)
def password_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request=request, name="password.html", context=_context(request))


@router.post("/ui/account/password", dependencies=[Depends(require_csrf)])
async def change_password(request: Request, db: Session = Depends(get_db)) -> RedirectResponse:
    user = _user(request); form = await _form(request)
    if not verify_password(form.get("current_password") or "", user.password_hash):
        raise HTTPException(422, "Current password is incorrect")
    new_password = form.get("new_password") or ""
    if new_password != (form.get("confirm_password") or ""):
        raise HTTPException(422, "New passwords do not match")
    if verify_password(new_password, user.password_hash): raise HTTPException(422, "Choose a new password")
    try: user.password_hash = hash_password(new_password)
    except ValueError as exc: raise HTTPException(422, str(exc)) from exc
    user.must_change_password = False; user.failed_login_attempts = 0; user.locked_until = None; user.session_version += 1
    _audit(db, "PASSWORD_CHANGED", request, actor_id=user.id, target_id=user.id); db.commit()
    token, _ = create_session(user); response = RedirectResponse("/ui?message=Password+updated", status_code=303)
    response.set_cookie(SESSION_COOKIE, token, max_age=get_settings().ui_session_hours * 3600,
        httponly=True, secure=get_settings().ui_cookie_secure, samesite="lax", path="/")
    return response


@router.get("/ui", response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    user = _user(request); own_review = models.JobReview.user_id == user.id; own_application = models.Application.user_id == user.id
    latest, attempt = _latest_verification_query()
    counts = {
        "jobs": db.scalar(select(func.count()).select_from(models.Job)) or 0,
        "open_jobs": db.scalar(select(func.count()).select_from(models.Job).where(models.Job.current_status == "OPEN")) or 0,
        "companies": db.scalar(select(func.count()).select_from(models.Company)) or 0,
        "applications": db.scalar(select(func.count()).select_from(models.Application).where(own_application)) or 0,
        "queue_attention": db.scalar(select(func.count()).select_from(models.CrawlQueueItem).where(
            models.CrawlQueueItem.status.in_(("BLOCKED_RETRY", "EXHAUSTED_NO_MATCH", "IN_PROGRESS")))) or 0,
        "reviewed": db.scalar(select(func.count()).select_from(models.JobReview).where(own_review)) or 0,
        "actionable": db.scalar(select(func.count()).select_from(models.JobReview).where(
            own_review, models.JobReview.decision.in_(("APPLY", "REFERRAL_FIRST")))) or 0,
        "verified_jobs": db.scalar(select(func.count(models.Job.id)).join(
            latest, latest.c.job_id == models.Job.id).join(attempt,
            (attempt.job_id == latest.c.job_id) & (attempt.verified_at == latest.c.verified_at)).where(
            attempt.status == "PASS", attempt.application_available.is_(True),
            models.Job.current_status == "OPEN")) or 0,
    }
    latest_run = db.scalar(select(models.CrawlRun).order_by(models.CrawlRun.started_at.desc()).limit(1))
    recent_runs = db.scalars(select(models.CrawlRun).order_by(models.CrawlRun.started_at.desc()).limit(8)).all()
    recent_failures = db.execute(select(models.CrawlAttempt, models.Company).join(
        models.CrawlQueueItem, models.CrawlQueueItem.id == models.CrawlAttempt.queue_item_id).join(
        models.Company, models.Company.id == models.CrawlQueueItem.company_id).where(
        models.CrawlAttempt.status == "FAILED").order_by(models.CrawlAttempt.started_at.desc()).limit(8)).all()
    top_jobs = db.execute(select(models.JobReview, models.Job, models.Company).join(
        models.Job, models.Job.id == models.JobReview.job_id).join(
        models.Company, models.Company.id == models.Job.company_id).where(
        own_review, models.JobReview.decision.in_(("APPLY", "REFERRAL_FIRST"))).order_by(
        models.JobReview.priority, models.JobReview.opportunity_quality.desc().nullslast()).limit(6)).all()
    next_actions = db.execute(select(models.JobReview, models.Job, models.Company).join(
        models.Job, models.Job.id == models.JobReview.job_id).join(
        models.Company, models.Company.id == models.Job.company_id).where(
        own_review, models.JobReview.next_action.is_not(None)).order_by(
        models.JobReview.next_action_at.asc().nullsfirst()).limit(6)).all()
    return templates.TemplateResponse(request=request, name="dashboard.html", context=_context(request, counts=counts,
        latest_run=latest_run, recent_runs=recent_runs, recent_failures=recent_failures,
        top_jobs=top_jobs, next_actions=next_actions))


@router.get("/ui/runs", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def runs(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    values = db.scalars(select(models.CrawlRun).order_by(models.CrawlRun.started_at.desc()).limit(100)).all()
    operations = db.scalars(select(models.OperationJob).order_by(
        models.OperationJob.requested_at.desc()).limit(20)).all()
    return templates.TemplateResponse(request=request, name="runs.html",
        context=_context(request, runs=values, operations=operations))


@router.get("/ui/runs/{run_id}", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def run_detail(run_id: uuid.UUID, request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    run = db.get(models.CrawlRun, run_id)
    if run is None: raise HTTPException(404, "Crawl run not found")
    attempts = db.execute(select(models.CrawlAttempt, models.Company).join(
        models.CrawlQueueItem, models.CrawlQueueItem.id == models.CrawlAttempt.queue_item_id).join(
        models.Company, models.Company.id == models.CrawlQueueItem.company_id).where(
        models.CrawlAttempt.crawl_run_id == run_id).order_by(models.CrawlAttempt.started_at)).all()
    company_counts = db.execute(select(models.Company.name, func.count(models.RawJobObservation.id)).join(
        models.RawJobObservation, models.RawJobObservation.company_id == models.Company.id).where(
        models.RawJobObservation.crawl_run_id == run_id).group_by(models.Company.name).order_by(
        func.count(models.RawJobObservation.id).desc())).all()
    verification_counts = db.execute(select(models.VerificationAttempt.status, func.count()).where(
        models.VerificationAttempt.crawl_run_id == run_id).group_by(models.VerificationAttempt.status)).all()
    plausible_count = len(plausible_job_ids_for_run(db, run_id))
    return templates.TemplateResponse(request=request, name="run_detail.html", context=_context(request, run=run, attempts=attempts,
        company_counts=company_counts, verification_counts=verification_counts, plausible_count=plausible_count))


@router.get("/ui/queue", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def queue(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    items = db.execute(select(models.CrawlQueueItem, models.Company).join(models.Company).order_by(
        models.CrawlQueueItem.priority.desc(), models.Company.name)).all()
    return templates.TemplateResponse(request=request, name="queue.html", context=_context(request, items=items))


@router.post("/ui/queue/{item_id}/retry", dependencies=[Depends(require_admin), Depends(require_csrf)])
def retry_queue_item(item_id: uuid.UUID, db: Session = Depends(get_db)) -> RedirectResponse:
    item = db.get(models.CrawlQueueItem, item_id)
    if item is None: raise HTTPException(404, "Queue item not found")
    if item.status == "IN_PROGRESS" and item.lease_expires_at and item.lease_expires_at > datetime.now(timezone.utc):
        raise HTTPException(409, "An active lease cannot be retried")
    item.status, item.next_scan_after = "PENDING", None
    item.lease_owner = item.lease_expires_at = None
    item.last_result = "MANUAL_RETRY"
    db.commit()
    return RedirectResponse("/ui/queue?message=Queued+for+retry", status_code=303)


@router.get("/ui/jobs", response_class=HTMLResponse)
def jobs(request: Request, q: str = "", status: str = "", provider: str = "",
         page: int = Query(1, ge=1), db: Session = Depends(get_db)) -> HTMLResponse:
    latest, attempt = _latest_verification_query()
    statement = select(models.Job, models.Company, attempt).join(models.Company).outerjoin(
        latest, latest.c.job_id == models.Job.id).outerjoin(attempt,
        (attempt.job_id == latest.c.job_id) & (attempt.verified_at == latest.c.verified_at))
    filters = []
    if q:
        pattern = f"%{q}%"
        filters.append(or_(models.Job.title.ilike(pattern), models.Company.name.ilike(pattern),
            models.Job.location_text.ilike(pattern), models.Job.external_requisition_id.ilike(pattern)))
    if status: filters.append(models.Job.current_status == status)
    if provider: filters.append(models.Job.ats_provider == provider)
    if filters: statement = statement.where(*filters)
    total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
    rows = db.execute(statement.order_by(models.Job.last_seen_at.desc()).offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)).all()
    providers = db.scalars(select(models.Job.ats_provider).where(models.Job.ats_provider.is_not(None)).distinct().order_by(models.Job.ats_provider)).all()
    return templates.TemplateResponse(request=request, name="jobs.html", context=_context(request, rows=rows, q=q, status=status,
        provider=provider, providers=providers, page=page, total=total, page_size=PAGE_SIZE))


@router.get("/ui/jobs/{job_id}", response_class=HTMLResponse)
def job_detail(job_id: uuid.UUID, request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    user = _user(request)
    job = db.get(models.Job, job_id)
    if job is None: raise HTTPException(404, "Job not found")
    attempts = db.scalars(select(models.VerificationAttempt).where(
        models.VerificationAttempt.job_id == job_id).order_by(models.VerificationAttempt.verified_at.desc()).limit(20)).all()
    events = db.scalars(select(models.JobStateEvent).where(models.JobStateEvent.job_id == job_id).order_by(
        models.JobStateEvent.occurred_at.desc()).limit(30)).all()
    snapshots = db.scalars(select(models.JobSnapshot).where(models.JobSnapshot.job_id == job_id).order_by(
        models.JobSnapshot.captured_at.desc()).limit(10)).all()
    applications = db.scalars(select(models.Application).where(models.Application.job_id == job_id,
        models.Application.user_id == user.id).order_by(
        models.Application.applied_at.desc())).all()
    resumes = db.scalars(select(models.ResumeVersion).where(models.ResumeVersion.user_id == user.id,
        models.ResumeVersion.is_active.is_(True)).order_by(
        models.ResumeVersion.name)).all()
    review = db.scalar(select(models.JobReview).where(models.JobReview.job_id == job_id, models.JobReview.user_id == user.id))
    return templates.TemplateResponse(request=request, name="job_detail.html", context=_context(request, job=job, attempts=attempts,
        events=events, snapshots=snapshots, applications=applications, resumes=resumes, review=review))


@router.get("/ui/shortlist", response_class=HTMLResponse)
def shortlist(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    rows = select_recommendations(db)
    return templates.TemplateResponse(request=request, name="shortlist.html", context=_context(request, rows=rows))


@router.get("/ui/applications", response_class=HTMLResponse)
def applications(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    rows = db.execute(select(models.Application, models.Job, models.Company).join(
        models.Job, models.Job.id == models.Application.job_id).join(models.Company).where(
        models.Application.user_id == _user(request).id).order_by(
        models.Application.applied_at.desc())).all()
    return templates.TemplateResponse(request=request, name="applications.html", context=_context(request, rows=rows))


@router.get("/ui/review", response_class=HTMLResponse)
def review_workspace(request: Request, decision: str = "", db: Session = Depends(get_db)) -> HTMLResponse:
    statement = select(models.Job, models.Company, models.JobReview).join(models.Company).outerjoin(
        models.JobReview, (models.JobReview.job_id == models.Job.id) &
        (models.JobReview.user_id == _user(request).id)).where(models.Job.current_status == "OPEN")
    if decision == "UNREVIEWED": statement = statement.where(models.JobReview.id.is_(None))
    elif decision: statement = statement.where(models.JobReview.decision == decision)
    rows = db.execute(statement.order_by(models.JobReview.priority.asc().nullslast(),
        models.Job.last_seen_at.desc())).all()
    rows = [row for row in rows if triage(row.Job.title, row.Job.location_text).plausible][:200]
    return templates.TemplateResponse(request=request, name="review.html",
        context=_context(request, rows=rows, decision=decision))


@router.post("/ui/jobs/{job_id}/review", dependencies=[Depends(require_csrf)])
async def save_review(job_id: uuid.UUID, request: Request, db: Session = Depends(get_db)) -> RedirectResponse:
    job = db.get(models.Job, job_id)
    if job is None: raise HTTPException(404, "Job not found")
    form = await _form(request)
    user = _user(request)
    review = db.scalar(select(models.JobReview).where(models.JobReview.job_id == job_id, models.JobReview.user_id == user.id))
    if review is None:
        review = models.JobReview(job_id=job_id, user_id=user.id, matches=[], gaps=[], ats_risks=[]); db.add(review)
    review.engineering_match = _score(form.get("engineering_match")); review.stack_match = _score(form.get("stack_match"))
    review.transition_value = _score(form.get("transition_value")); review.opportunity_quality = _score(form.get("opportunity_quality"))
    review.interview_probability = _score(form.get("interview_probability"))
    review.decision = form.get("decision", "RESEARCH"); review.priority = form.get("priority", "P2")
    review.matches = _lines(form.get("matches")); review.gaps = _gaps(form.get("gaps")); review.ats_risks = _lines(form.get("ats_risks"))
    review.rationale = form.get("rationale") or None; review.next_action = form.get("next_action") or None
    next_at = form.get("next_action_at")
    review.next_action_at = datetime.fromisoformat(next_at).replace(tzinfo=timezone.utc) if next_at else None
    review.assessed_by = "MANUAL"; db.commit()
    return RedirectResponse(f"/ui/jobs/{job_id}?message=Review+saved", status_code=303)


@router.get("/ui/analytics", response_class=HTMLResponse)
def analytics(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    user_id = _user(request).id
    decisions = db.execute(select(models.JobReview.decision, func.count()).where(models.JobReview.user_id == user_id).group_by(models.JobReview.decision)).all()
    app_statuses = db.execute(select(models.Application.status, func.count()).where(models.Application.user_id == user_id).group_by(models.Application.status)).all()
    providers = db.execute(select(models.Job.ats_provider, func.count(models.Job.id),
        func.count(models.JobReview.id)).outerjoin(models.JobReview,
        (models.JobReview.job_id == models.Job.id) & (models.JobReview.user_id == user_id)).group_by(models.Job.ats_provider).order_by(
        func.count(models.Job.id).desc())).all()
    sources = db.execute(select(models.ScanRun.source, func.count(models.ScanJobResult.id)).outerjoin(
        models.ScanJobResult, models.ScanJobResult.scan_run_id == models.ScanRun.id).group_by(models.ScanRun.source)).all()
    return templates.TemplateResponse(request=request, name="analytics.html", context=_context(request,
        decisions=decisions, app_statuses=app_statuses, providers=providers, sources=sources))


@router.get("/ui/companies", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def companies(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    rows = db.execute(select(models.Company, models.CompanyDiscoverySource, models.CrawlQueueItem).outerjoin(
        models.CompanyDiscoverySource).outerjoin(models.CrawlQueueItem).order_by(models.Company.name)).all()
    return templates.TemplateResponse(request=request, name="companies.html", context=_context(request, rows=rows))


@router.get("/ui/discovery", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def discovery(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    source_stats = db.execute(select(models.CandidateSourceOccurrence.channel,
        func.count(func.distinct(models.CandidateSourceOccurrence.candidate_id)),
        func.max(models.CandidateSourceOccurrence.discovered_at)).group_by(
        models.CandidateSourceOccurrence.channel).order_by(
        func.count(func.distinct(models.CandidateSourceOccurrence.candidate_id)).desc())).all()
    candidates = db.scalars(select(models.DiscoveredCandidate).order_by(
        models.DiscoveredCandidate.last_seen_at.desc()).limit(100)).all()
    coverage = {"companies": db.scalar(select(func.count()).select_from(models.Company)) or 0,
        "queued_companies": db.scalar(select(func.count()).select_from(models.CrawlQueueItem).where(
            models.CrawlQueueItem.status != "DISABLED")) or 0,
        "candidates": db.scalar(select(func.count()).select_from(models.DiscoveredCandidate)) or 0,
        "promoted": db.scalar(select(func.count()).select_from(models.DiscoveredCandidate).where(
            models.DiscoveredCandidate.promoted_job_id.is_not(None))) or 0}
    source_runs = db.scalars(select(models.ScanRun).where(
        models.ScanRun.scan_version.like("discovery-%")).order_by(models.ScanRun.started_at.desc()).limit(20)).all()
    companies = db.scalars(select(models.Company).order_by(models.Company.name)).all()
    return templates.TemplateResponse(request=request, name="discovery.html", context=_context(request,
        source_stats=source_stats, source_runs=source_runs, candidates=candidates, companies=companies, coverage=coverage))


@router.post("/ui/discovery/{candidate_id}/disposition", dependencies=[Depends(require_admin), Depends(require_csrf)])
async def set_candidate_disposition(candidate_id: uuid.UUID, request: Request, db: Session = Depends(get_db)) -> RedirectResponse:
    candidate = db.get(models.DiscoveredCandidate, candidate_id)
    if candidate is None: raise HTTPException(404, "Candidate not found")
    form = await _form(request); disposition = (form.get("disposition") or "").upper()
    if disposition not in ("NEW", "REVIEW", "REJECTED", "UNSUPPORTED"):
        raise HTTPException(422, "Invalid candidate disposition")
    candidate.disposition = disposition; candidate.disposition_reason = (form.get("reason") or "").strip() or None
    candidate.reviewed_at = datetime.now(timezone.utc); candidate.reviewed_by_user_id = _user(request).id
    db.commit()
    return RedirectResponse("/ui/discovery?message=Candidate+updated", status_code=303)


@router.post("/ui/discovery/{candidate_id}/promote", dependencies=[Depends(require_admin), Depends(require_csrf)])
async def promote_candidate(candidate_id: uuid.UUID, request: Request, db: Session = Depends(get_db)) -> RedirectResponse:
    candidate = db.get(models.DiscoveredCandidate, candidate_id)
    if candidate is None: raise HTTPException(404, "Candidate not found")
    form = await _form(request)
    try: company_id = uuid.UUID(form.get("company_id", ""))
    except ValueError as exc: raise HTTPException(422, "A company is required") from exc
    company = db.get(models.Company, company_id)
    provider = (form.get("ats_provider") or "").strip().casefold()
    requisition = (form.get("requisition_id") or "").strip()
    title = (form.get("title") or candidate.discovered_title or "").strip()
    canonical_url = (form.get("canonical_url") or candidate.discovered_url).strip()
    location = (form.get("location") or "").strip() or None
    india = (form.get("india_eligibility") or "UNVERIFIED").upper()
    evidence = (form.get("evidence") or "").strip()
    if company is None or provider not in ("greenhouse", "lever", "ashby", "workday", "smartrecruiters", "successfactors", "custom"):
        raise HTTPException(422, "A valid company and provider are required")
    if not requisition or not title or not evidence: raise HTTPException(422, "Requisition, title, and promotion evidence are required")
    if india not in ("UNVERIFIED", "VERIFIED_INDIA", "VERIFIED_INDIA_REMOTE"):
        raise HTTPException(422, "Invalid India eligibility")
    try:
        normalized = service.normalize_url(validate_public_https_url(canonical_url))
        result = service.upsert_job(db, schemas.JobUpsertRequest(
            company=schemas.CompanyInput(name=company.name, canonical_domain=company.canonical_domain,
                careers_url=company.careers_url),
            job=schemas.JobInput(ats_provider=provider, external_requisition_id=requisition,
                canonical_url=normalized, title=title, location_text=location,
                india_eligibility=india, current_status="UNVERIFIED", application_available=False)))
    except ValueError as exc: raise HTTPException(409, str(exc)) from exc
    candidate = db.get(models.DiscoveredCandidate, candidate_id)
    candidate.promoted_job_id = result.job_id; candidate.disposition = "PROMOTED"
    candidate.disposition_reason = evidence; candidate.reviewed_at = datetime.now(timezone.utc)
    candidate.reviewed_by_user_id = _user(request).id; db.commit()
    operation_id = enqueue_verify_job(requested_by_user_id=_user(request).id, job_id=result.job_id)
    return RedirectResponse(f"/ui/discovery?message=Promoted+and+verification+queued+as+{str(operation_id)[:8]}", status_code=303)


@router.get("/ui/admin/users", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def users(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    rows = db.scalars(select(models.User).order_by(models.User.is_active.desc(), models.User.display_name)).all()
    return templates.TemplateResponse(request=request, name="users.html", context=_context(request, rows=rows))


@router.post("/ui/admin/users", dependencies=[Depends(require_admin), Depends(require_csrf)])
async def add_user(request: Request, db: Session = Depends(get_db)) -> RedirectResponse:
    form = await _form(request); email = (form.get("email") or "").strip().casefold()
    display_name = (form.get("display_name") or "").strip(); role = (form.get("role") or "USER").upper()
    if not email or "@" not in email or not display_name or role not in ("ADMIN", "USER"):
        raise HTTPException(422, "A valid email, display name, and role are required")
    if find_user_by_email(db, email): raise HTTPException(409, "An account with this email already exists")
    try: password_hash = hash_password(form.get("password") or "")
    except ValueError as exc: raise HTTPException(422, str(exc)) from exc
    target = models.User(email=email, display_name=display_name, role=role, password_hash=password_hash,
        is_active=True, must_change_password=True); db.add(target); db.flush()
    _audit(db, "USER_CREATED", request, actor_id=_user(request).id, target_id=target.id, role=role); db.commit()
    return RedirectResponse("/ui/admin/users?message=Account+created", status_code=303)


@router.post("/ui/admin/users/{user_id}/status", dependencies=[Depends(require_admin), Depends(require_csrf)])
async def update_user_status(user_id: uuid.UUID, request: Request, db: Session = Depends(get_db)) -> RedirectResponse:
    target = db.get(models.User, user_id)
    if target is None: raise HTTPException(404, "User not found")
    if target.id == _user(request).id: raise HTTPException(409, "You cannot disable your own account")
    form = await _form(request); target.is_active = form.get("is_active") == "true"
    target.failed_login_attempts, target.locked_until = 0, None
    if not target.is_active: target.session_version += 1
    _audit(db, "USER_STATUS_CHANGED", request, actor_id=_user(request).id, target_id=target.id,
        is_active=target.is_active); db.commit()
    return RedirectResponse("/ui/admin/users?message=Account+updated", status_code=303)


@router.post("/ui/admin/users/{user_id}/password", dependencies=[Depends(require_admin), Depends(require_csrf)])
async def reset_user_password(user_id: uuid.UUID, request: Request, db: Session = Depends(get_db)) -> RedirectResponse:
    target = db.get(models.User, user_id)
    if target is None: raise HTTPException(404, "User not found")
    form = await _form(request)
    try: target.password_hash = hash_password(form.get("password") or "")
    except ValueError as exc: raise HTTPException(422, str(exc)) from exc
    target.must_change_password = True; target.failed_login_attempts = 0; target.locked_until = None; target.session_version += 1
    _audit(db, "PASSWORD_RESET_BY_ADMIN", request, actor_id=_user(request).id, target_id=target.id); db.commit()
    return RedirectResponse("/ui/admin/users?message=Temporary+password+set", status_code=303)


@router.get("/ui/resumes", response_class=HTMLResponse)
def resumes(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    rows = db.scalars(select(models.ResumeVersion).where(models.ResumeVersion.user_id == _user(request).id).order_by(models.ResumeVersion.is_active.desc(),
        models.ResumeVersion.updated_at.desc())).all()
    return templates.TemplateResponse(request=request, name="resumes.html", context=_context(request, rows=rows))


@router.post("/ui/resumes", dependencies=[Depends(require_csrf)])
async def add_resume(request: Request, db: Session = Depends(get_db)) -> RedirectResponse:
    form = await _form(request)
    name, target = (form.get("name") or "").strip(), (form.get("target") or "").strip()
    if not name or not target: raise HTTPException(422, "Name and target are required")
    db.add(models.ResumeVersion(user_id=_user(request).id, name=name, target=target, file_path=form.get("file_path") or None,
        notes=form.get("notes") or None, is_active=True)); db.commit()
    return RedirectResponse("/ui/resumes?message=Resume+version+added", status_code=303)


@router.get("/ui/applications/{application_id}", response_class=HTMLResponse)
def application_detail(application_id: uuid.UUID, request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    application = db.get(models.Application, application_id)
    if application is None or application.user_id != _user(request).id: raise HTTPException(404, "Application not found")
    events = db.scalars(select(models.ApplicationEvent).where(
        models.ApplicationEvent.application_id == application_id).order_by(models.ApplicationEvent.occurred_at.desc())).all()
    job = db.get(models.Job, application.job_id)
    company = db.get(models.Company, job.company_id)
    return templates.TemplateResponse(request=request, name="application_detail.html",
        context=_context(request, application=application, job=job, company=company, events=events))


@router.post("/ui/applications/{application_id}/events", dependencies=[Depends(require_csrf)])
async def add_application_event(application_id: uuid.UUID, request: Request,
                                db: Session = Depends(get_db)) -> RedirectResponse:
    application = db.get(models.Application, application_id)
    if application is None or application.user_id != _user(request).id: raise HTTPException(404, "Application not found")
    form = await _form(request); event_type = (form.get("event_type") or "NOTE").strip().upper()
    db.add(models.ApplicationEvent(application_id=application_id, event_type=event_type,
        occurred_at=datetime.now(timezone.utc), source="PRIVATE_UI", details=form.get("details") or None,
        metadata_json={})); db.commit()
    return RedirectResponse(f"/ui/applications/{application_id}?message=Event+added", status_code=303)


@router.post("/ui/jobs/{job_id}/applications", dependencies=[Depends(require_csrf)])
async def add_application(job_id: uuid.UUID, request: Request, db: Session = Depends(get_db)) -> RedirectResponse:
    if db.get(models.Job, job_id) is None: raise HTTPException(404, "Job not found")
    form = await _form(request)
    applied_at = datetime.fromisoformat(form.get("applied_at", "").replace("Z", "+00:00")) if form.get("applied_at") else datetime.now(timezone.utc)
    if applied_at.tzinfo is None: applied_at = applied_at.replace(tzinfo=timezone.utc)
    resume_id = uuid.UUID(form["resume_version_id"]) if form.get("resume_version_id") else None
    if resume_id and db.scalar(select(models.ResumeVersion.id).where(models.ResumeVersion.id == resume_id,
            models.ResumeVersion.user_id == _user(request).id)) is None: raise HTTPException(422, "Invalid resume variant")
    db.add(models.Application(user_id=_user(request).id, job_id=job_id, applied_at=applied_at,
        application_method=form.get("method", "DIRECT") or "DIRECT",
        status=form.get("status", "APPLIED") or "APPLIED",
        resume_version_id=resume_id,
        referral_person=form.get("referral_person") or None, notes=form.get("notes") or None))
    db.commit()
    return RedirectResponse(f"/ui/jobs/{job_id}?message=Application+recorded", status_code=303)


@router.post("/ui/applications/{application_id}/status", dependencies=[Depends(require_csrf)])
async def update_application(application_id: uuid.UUID, request: Request,
                             db: Session = Depends(get_db)) -> RedirectResponse:
    application = db.get(models.Application, application_id)
    if application is None or application.user_id != _user(request).id: raise HTTPException(404, "Application not found")
    form = await _form(request)
    new_status = (form.get("status") or "").strip().upper()
    if not new_status: raise HTTPException(422, "Status is required")
    application.status = new_status
    db.add(models.ApplicationEvent(application_id=application.id, event_type="STATUS_CHANGED",
        occurred_at=datetime.now(timezone.utc), source="PRIVATE_UI",
        details=form.get("details") or f"Status changed to {new_status}", metadata_json={"status": new_status}))
    db.commit()
    return RedirectResponse("/ui/applications?message=Status+updated", status_code=303)


@router.post("/ui/crawl", dependencies=[Depends(require_admin), Depends(require_csrf)])
async def start_crawl(request: Request) -> RedirectResponse:
    form = await _form(request)
    max_companies = max(1, min(int(form.get("max_companies", "8")), 100))
    operation_id = enqueue_daily_run(requested_by_user_id=_user(request).id, max_companies=max_companies)
    return RedirectResponse(f"/ui/runs?message=Run+queued+as+{str(operation_id)[:8]}", status_code=303)


async def _verify_background(run_id: uuid.UUID) -> None:
    with SessionLocal() as db: job_ids = plausible_job_ids_for_run(db, run_id)
    semaphore = asyncio.Semaphore(4); limiter = HostRateLimiter()
    async with httpx.AsyncClient(timeout=30, follow_redirects=False,
            headers={"User-Agent": "AnmolCareerCrawler/0.1 (+private operations UI verification)"}) as client:
        async def one(job_id):
            async with semaphore:
                with SessionLocal() as db: await verify_exact_job(db, client, job_id, limiter, run_id)
        await asyncio.gather(*(one(job_id) for job_id in job_ids))


@router.post("/ui/runs/{run_id}/verify", dependencies=[Depends(require_admin), Depends(require_csrf)])
def start_verification(run_id: uuid.UUID, background: BackgroundTasks,
                       db: Session = Depends(get_db)) -> RedirectResponse:
    run = db.get(models.CrawlRun, run_id)
    if run is None: raise HTTPException(404, "Crawl run not found")
    if run.status == "RUNNING": raise HTTPException(409, "Cannot verify an unfinished run")
    background.add_task(_verify_background, run_id)
    return RedirectResponse(f"/ui/runs/{run_id}?message=Verification+started", status_code=303)


def _csv_response(db: Session, run_id: uuid.UUID, verified_only: bool) -> Response:
    run = db.get(models.CrawlRun, run_id)
    if run is None: raise HTTPException(404, "Crawl run not found")
    if verified_only:
        from job_intelligence.crawler.export import HEADERS, shortlist_rows
        output = io.StringIO(); writer = csv.DictWriter(output, fieldnames=HEADERS)
        writer.writeheader(); writer.writerows(shortlist_rows(db, run_id))
        return Response(output.getvalue(), media_type="text/csv", headers={
            "Content-Disposition": f'attachment; filename="verified-shortlist-{str(run_id)[:8]}.csv"'})
    rows = db.execute(select(models.RawJobObservation, models.Company).join(models.Company).where(
        models.RawJobObservation.crawl_run_id == run_id).order_by(models.Company.name,
        models.RawJobObservation.title_raw)).all()
    if verified_only:
        latest, attempt = _latest_verification_query()
        passed = set(db.scalars(select(models.Job.id).join(latest, latest.c.job_id == models.Job.id).join(
            attempt, (attempt.job_id == latest.c.job_id) & (attempt.verified_at == latest.c.verified_at)).where(
            attempt.status == "PASS", attempt.application_available.is_(True))).all())
        rows = [(observation, company) for observation, company in rows
            if observation.job_id in passed and triage(observation.title_raw, observation.location_raw).plausible]
    output = io.StringIO(); writer = csv.writer(output)
    writer.writerow(("run_id", "company", "title", "location", "provider", "requisition_id", "job_url", "result"))
    for observation, company in rows:
        result = "VERIFIED_SHORTLIST" if verified_only else triage(observation.title_raw, observation.location_raw).result_code
        writer.writerow((run_id, company.name, observation.title_raw, observation.location_raw,
            observation.ats_provider, observation.external_requisition_id, observation.source_url, result))
    suffix = "verified-shortlist" if verified_only else "scan-results"
    return Response(output.getvalue(), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{suffix}-{str(run_id)[:8]}.csv"'})


@router.get("/ui/runs/{run_id}/export.csv", dependencies=[Depends(require_admin)])
def export_run_csv(run_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    return _csv_response(db, run_id, False)


@router.get("/ui/runs/{run_id}/shortlist.csv", dependencies=[Depends(require_admin)])
def export_shortlist_csv(run_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    return _csv_response(db, run_id, True)

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.staticfiles import StaticFiles
from pathlib import Path

from job_intelligence import models, schemas, service
from job_intelligence.db import get_db
from job_intelligence.security import require_api_token
from job_intelligence.ui import public_router as public_ui_router, router as ui_router

app = FastAPI(title="Job Intelligence", version="0.1.0")
app.mount("/ui/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="ui-static")
api = APIRouter(dependencies=[Depends(require_api_token)])


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
    if request.url.path.startswith(("/ui", "/login", "/logout")):
        response.headers["Cache-Control"] = "no-store"
    return response


@api.get("/health")
def health() -> dict:
    return {"status": "ok"}


@api.post("/api/v1/scan-runs", status_code=201)
def create_scan_run(body: schemas.ScanRunCreate, db: Session = Depends(get_db)) -> dict:
    run = models.ScanRun(
        started_at=body.started_at or datetime.now(timezone.utc), source=body.source,
        scan_version=body.scan_version, metadata_json=body.metadata,
    )
    db.add(run)
    db.commit()
    return {"scan_run_id": run.id, "started_at": run.started_at}


@api.patch("/api/v1/scan-runs/{scan_run_id}")
def finish_scan_run(scan_run_id: uuid.UUID, body: schemas.ScanRunFinish, db: Session = Depends(get_db)) -> dict:
    run = db.get(models.ScanRun, scan_run_id)
    if run is None:
        raise HTTPException(404, "Scan run not found")
    run.finished_at = body.finished_at or datetime.now(timezone.utc)
    run.status = "COMPLETED"
    run.candidate_count = body.candidate_count
    run.verified_count = body.verified_count
    run.recommended_count = body.recommended_count
    if body.metadata is not None:
        run.metadata_json = body.metadata
    db.commit()
    return {"scan_run_id": run.id, "finished_at": run.finished_at}


@api.post("/api/v1/scan-runs/{scan_run_id}/results", status_code=201)
def add_scan_results(scan_run_id: uuid.UUID, body: schemas.ScanResultsRequest, db: Session = Depends(get_db)) -> dict:
    try:
        return service.add_scan_results(db, scan_run_id, body)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "A result for this URL already exists in the scan") from exc


@api.get("/api/v1/jobs/lookup")
def lookup_job(
    ats_provider: str | None = None,
    requisition_id: str | None = None,
    canonical_url: str | None = None,
    db: Session = Depends(get_db),
) -> dict:
    if not ((ats_provider and requisition_id) or canonical_url):
        raise HTTPException(422, "Provide provider+requisition_id or canonical_url")
    return service.lookup_job(db, ats_provider, requisition_id, canonical_url)


@api.post("/api/v1/jobs/upsert")
def upsert_job(body: schemas.JobUpsertRequest, db: Session = Depends(get_db)) -> schemas.JobUpsertResponse:
    try:
        return service.upsert_job(db, body)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Job identity conflicts with an existing record") from exc


@api.get("/api/v1/context/job-scan")
def job_scan_context(db: Session = Depends(get_db)) -> dict:
    return service.build_context(db)


@api.post("/api/v1/applications", status_code=201)
def create_application(body: schemas.ApplicationCreate, db: Session = Depends(get_db)) -> dict:
    if db.get(models.Job, body.job_id) is None:
        raise HTTPException(404, "Job not found")
    application = models.Application(
        job_id=body.job_id, applied_at=body.applied_at, application_method=body.method,
        resume_version_id=body.resume_version_id, status=body.status,
        referral_person=body.referral_person, notes=body.notes,
    )
    db.add(application)
    db.commit()
    return {"application_id": application.id, "status": application.status}


@api.post("/api/v1/applications/{application_id}/events", status_code=201)
def create_application_event(application_id: uuid.UUID, body: schemas.ApplicationEventCreate,
                             db: Session = Depends(get_db)) -> dict:
    application = db.get(models.Application, application_id)
    if application is None:
        raise HTTPException(404, "Application not found")
    event = models.ApplicationEvent(
        application_id=application_id, event_type=body.event_type, occurred_at=body.occurred_at,
        source=body.source, details=body.details, metadata_json=body.metadata,
    )
    db.add(event)
    db.commit()
    return {"event_id": event.id}


app.include_router(api)
app.include_router(public_ui_router)
app.include_router(ui_router)

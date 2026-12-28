import argparse
import logging
import socket
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from job_intelligence import models
from job_intelligence.db import SessionLocal


UNLIMITED_COMPANIES = 0
logger = logging.getLogger("job_intelligence.operations")


def enqueue_daily_run(*, requested_by_user_id: uuid.UUID | None, max_companies: int) -> uuid.UUID:
    # Automatic runs drain every currently due queue item. Zero is the durable
    # unlimited sentinel; UI requests retain their explicit user-selected cap.
    if requested_by_user_id is None:
        max_companies = UNLIMITED_COMPANIES
    with SessionLocal() as db:
        active = db.scalar(select(models.OperationJob).where(models.OperationJob.operation_type == "DAILY_RUN",
            models.OperationJob.status.in_(("QUEUED", "RUNNING"))).limit(1))
        if active is not None: return active.id
        job = models.OperationJob(operation_type="DAILY_RUN", status="QUEUED",
            dedupe_key="daily",
            payload_json={"max_companies": max_companies}, result_json={},
            requested_by_user_id=requested_by_user_id)
        db.add(job)
        try:
            db.commit(); return job.id
        except IntegrityError:
            db.rollback()
            active = db.scalar(select(models.OperationJob).where(models.OperationJob.operation_type == "DAILY_RUN",
                models.OperationJob.status.in_(("QUEUED", "RUNNING"))).limit(1))
            if active is None: raise
            return active.id


def enqueue_verify_job(*, requested_by_user_id: uuid.UUID | None, job_id: uuid.UUID) -> uuid.UUID:
    key = str(job_id)
    with SessionLocal() as db:
        active = db.scalar(select(models.OperationJob).where(models.OperationJob.operation_type == "VERIFY_JOB",
            models.OperationJob.dedupe_key == key, models.OperationJob.status.in_(("QUEUED", "RUNNING"))).limit(1))
        if active is not None: return active.id
        operation = models.OperationJob(operation_type="VERIFY_JOB", dedupe_key=key, status="QUEUED",
            payload_json={"job_id": key}, result_json={}, requested_by_user_id=requested_by_user_id)
        db.add(operation)
        try:
            db.commit(); return operation.id
        except IntegrityError:
            db.rollback()
            active = db.scalar(select(models.OperationJob).where(models.OperationJob.operation_type == "VERIFY_JOB",
                models.OperationJob.dedupe_key == key, models.OperationJob.status.in_(("QUEUED", "RUNNING"))).limit(1))
            if active is None: raise
            return active.id


def _claim(worker_id: str) -> uuid.UUID | None:
    with SessionLocal() as db:
        stale_before = datetime.now(timezone.utc) - timedelta(hours=2)
        stale = db.scalars(select(models.OperationJob).where(models.OperationJob.status == "RUNNING",
            models.OperationJob.started_at < stale_before).with_for_update(skip_locked=True)).all()
        for job in stale:
            job.status, job.finished_at, job.error_message = "FAILED", datetime.now(timezone.utc), "Worker lease expired"
        job = db.scalar(select(models.OperationJob).where(models.OperationJob.status == "QUEUED").order_by(
            models.OperationJob.requested_at).with_for_update(skip_locked=True).limit(1))
        if job is None: db.commit(); return None
        job.status, job.started_at, job.worker_id = "RUNNING", datetime.now(timezone.utc), worker_id
        db.commit(); return job.id


async def work_one(worker_id: str | None = None) -> bool:
    worker_id = worker_id or f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
    job_id = _claim(worker_id)
    if job_id is None: return False
    try:
        with SessionLocal() as db:
            job = db.get(models.OperationJob, job_id); payload = dict(job.payload_json)
        if job.operation_type == "DAILY_RUN":
            from job_intelligence.crawler.cli import daily_run
            result = await daily_run(argparse.Namespace(recovery_minutes=30, timeout=20, concurrency=12,
                page_size=100, max_companies=int(payload.get("max_companies", UNLIMITED_COMPANIES)),
                verification_concurrency=4, verification_timeout=20, export_dir=Path("exports"),
                discover_sources=True))
        else:
            import httpx
            from job_intelligence.crawler.verification import verify_exact_job
            async with httpx.AsyncClient(timeout=20, follow_redirects=False,
                    headers={"User-Agent": "AnmolCareerCrawler/0.1 (+durable exact verification)"}) as client:
                with SessionLocal() as db:
                    attempt = await verify_exact_job(db, client, uuid.UUID(payload["job_id"]))
                    result = {"job_id": payload["job_id"], "verification_status": attempt.status,
                        "failure_class": attempt.failure_class}
        with SessionLocal() as db:
            job = db.get(models.OperationJob, job_id); job.status = "SUCCEEDED"
            job.finished_at, job.result_json = datetime.now(timezone.utc), result or {}; db.commit()
    except Exception as exc:
        logger.exception("operation %s failed", job_id)
        with SessionLocal() as db:
            job = db.get(models.OperationJob, job_id); job.status = "FAILED"
            job.finished_at, job.error_message = datetime.now(timezone.utc), str(exc)[:2000]; db.commit()
    return True


async def work_operations(max_jobs: int = 10) -> int:
    processed = 0
    while processed < max_jobs and await work_one(): processed += 1
    return processed


def operational_health(max_success_age_hours: int = 26) -> tuple[dict, bool]:
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        latest_success = db.scalar(select(models.OperationJob).where(
            models.OperationJob.operation_type == "DAILY_RUN", models.OperationJob.status == "SUCCEEDED").order_by(
            models.OperationJob.finished_at.desc()).limit(1))
        active = db.scalar(select(func.count()).select_from(models.OperationJob).where(
            models.OperationJob.status.in_(("QUEUED", "RUNNING")))) or 0
        operation_failures = db.scalar(select(func.count()).select_from(models.OperationJob).where(
            models.OperationJob.status == "FAILED", models.OperationJob.finished_at >= now - timedelta(hours=24))) or 0
        source_failures = db.scalar(select(func.count()).select_from(models.ScanRun).where(
            models.ScanRun.status == "FAILED", models.ScanRun.finished_at >= now - timedelta(hours=24))) or 0
        blocked_sources = db.scalar(select(func.count()).select_from(models.CrawlQueueItem).where(
            models.CrawlQueueItem.status.in_(("BLOCKED_RETRY", "EXHAUSTED_NO_MATCH")))) or 0
    age_hours = ((now - latest_success.finished_at).total_seconds() / 3600
        if latest_success and latest_success.finished_at else None)
    healthy = operation_failures == 0 and source_failures == 0 and blocked_sources == 0 and (
        age_hours is not None and age_hours <= max_success_age_hours)
    return {"status": "ok" if healthy else "attention", "active_operations": active,
        "operation_failures_24h": operation_failures, "source_failures_24h": source_failures,
        "blocked_sources": blocked_sources, "last_success_age_hours": round(age_hours, 2) if age_hours is not None else None}, healthy

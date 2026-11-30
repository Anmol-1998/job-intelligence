import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from job_intelligence import models


def claim_next(db: Session, *, worker_id: str, lease_seconds: int = 300,
               now: datetime | None = None) -> models.CrawlQueueItem | None:
    """Atomically lease one due queue item across competing workers."""
    now = now or datetime.now(timezone.utc)
    due = or_(models.CrawlQueueItem.next_scan_after.is_(None), models.CrawlQueueItem.next_scan_after <= now)
    expired = or_(
        models.CrawlQueueItem.status.in_(["PENDING", "SCANNED", "BLOCKED_RETRY", "EXHAUSTED_NO_MATCH"]),
        (models.CrawlQueueItem.status == "IN_PROGRESS") & (models.CrawlQueueItem.lease_expires_at < now),
    )
    item = db.scalar(select(models.CrawlQueueItem).where(due, expired)
        .order_by(models.CrawlQueueItem.priority.desc(), models.CrawlQueueItem.next_scan_after.asc().nullsfirst())
        .with_for_update(skip_locked=True).limit(1))
    if item is None:
        db.commit()
        return None
    item.status = "IN_PROGRESS"
    item.lease_owner = worker_id
    item.lease_expires_at = now + timedelta(seconds=lease_seconds)
    db.commit()
    return item


def checkpoint(db: Session, *, item_id: uuid.UUID, worker_id: str,
               cursor: dict[str, object] | None, completed: bool,
               result: str, next_scan_after: datetime | None = None) -> None:
    item = db.scalar(select(models.CrawlQueueItem).where(
        models.CrawlQueueItem.id == item_id,
        models.CrawlQueueItem.status == "IN_PROGRESS",
        models.CrawlQueueItem.lease_owner == worker_id,
    ).with_for_update())
    if item is None:
        raise RuntimeError("crawl queue lease is missing or owned by another worker")
    item.cursor_state = cursor or {}
    item.last_result = result
    item.status = "SCANNED" if completed else "PENDING"
    item.next_scan_after = next_scan_after
    item.lease_owner = None
    item.lease_expires_at = None
    db.commit()


def save_cursor(db: Session, *, item_id: uuid.UUID, worker_id: str,
                cursor: dict[str, object], lease_seconds: int = 300,
                now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    item = db.scalar(select(models.CrawlQueueItem).where(
        models.CrawlQueueItem.id == item_id,
        models.CrawlQueueItem.status == "IN_PROGRESS",
        models.CrawlQueueItem.lease_owner == worker_id,
    ).with_for_update())
    if item is None:
        raise RuntimeError("crawl queue lease is missing or owned by another worker")
    item.cursor_state = cursor
    item.lease_expires_at = now + timedelta(seconds=lease_seconds)
    db.commit()

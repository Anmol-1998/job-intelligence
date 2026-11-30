from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class RawJob:
    ats_provider: str
    external_requisition_id: str
    source_url: str
    application_url: str
    title: str
    location: str | None
    description: str
    posted_at: datetime | None
    updated_at: datetime | None
    raw_payload: dict[str, Any]


@dataclass(frozen=True, slots=True)
class AdapterPage:
    jobs: tuple[RawJob, ...]
    next_cursor: dict[str, Any] | None
    authoritative_complete: bool

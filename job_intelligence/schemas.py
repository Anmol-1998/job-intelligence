import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


class CompanyInput(BaseModel):
    name: str = Field(min_length=1)
    canonical_domain: str | None = None
    careers_url: str | None = None


class JobInput(BaseModel):
    ats_provider: str | None = None
    external_requisition_id: str | None = None
    canonical_url: str
    title: str
    location_text: str | None = None
    country_code: str | None = None
    city: str | None = None
    region: str | None = None
    work_mode: str = "UNKNOWN"
    india_eligibility: str = "UNVERIFIED"
    employment_type: str = "UNKNOWN"
    seniority: str | None = None
    posted_at: datetime | None = None
    updated_at_source: datetime | None = None
    current_status: str = "UNVERIFIED"
    application_available: bool = False


class SnapshotInput(BaseModel):
    captured_at: datetime
    source_url: str | None = None
    title: str | None = None
    location_text: str | None = None
    description_text: str
    apply_available: bool
    india_eligibility: str
    content_hash: str = Field(pattern=r"^[a-fA-F0-9]{64}$")
    raw_payload: dict | None = None


class JobUpsertRequest(BaseModel):
    company: CompanyInput
    job: JobInput
    snapshot: SnapshotInput | None = None


class JobUpsertResponse(BaseModel):
    job_id: uuid.UUID
    created: bool
    snapshot_created: bool
    changed_fields: list[str]


class ScanRunCreate(BaseModel):
    source: str
    scan_version: str
    started_at: datetime | None = None
    metadata: dict = Field(default_factory=dict)


class ScanRunFinish(BaseModel):
    finished_at: datetime | None = None
    candidate_count: int = Field(ge=0)
    verified_count: int = Field(ge=0)
    recommended_count: int = Field(ge=0)
    metadata: dict | None = None


class ScanResultInput(BaseModel):
    job_id: uuid.UUID | None = None
    discovered_url: str
    discovered_title: str | None = None
    discovered_company: str | None = None
    result: str
    reason: str


class ScanResultsRequest(BaseModel):
    results: list[ScanResultInput] = Field(min_length=1, max_length=500)


class ApplicationCreate(BaseModel):
    job_id: uuid.UUID
    applied_at: datetime
    method: str
    resume_version_id: uuid.UUID | None = None
    status: str = "APPLIED"
    referral_person: str | None = None
    notes: str | None = None


class ApplicationEventCreate(BaseModel):
    event_type: str
    occurred_at: datetime
    source: str
    details: str | None = None
    metadata: dict = Field(default_factory=dict)


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


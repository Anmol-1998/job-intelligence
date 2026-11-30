import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from job_intelligence.db import Base


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class User(TimestampMixin, Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False, default="USER")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    session_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_login_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint("role IN ('ADMIN','USER')", name="ck_users_role"),
        Index("uq_users_email_lower", func.lower(email), unique=True),
    )


class SecurityAuditEvent(Base):
    __tablename__ = "security_audit_events"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    target_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    metadata_json: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    __table_args__ = (Index("ix_security_audit_time", "occurred_at"),)


class Company(TimestampMixin, Base):
    __tablename__ = "companies"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    company_key: Mapped[str | None] = mapped_column(Text)
    canonical_domain: Mapped[str | None] = mapped_column(Text)
    careers_url: Mapped[str | None] = mapped_column(Text)
    linkedin_url: Mapped[str | None] = mapped_column(Text)
    industry: Mapped[str | None] = mapped_column(Text)
    company_size: Mapped[str | None] = mapped_column(Text)
    headquarters: Mapped[str | None] = mapped_column(Text)
    jobs: Mapped[list["Job"]] = relationship(back_populates="company")
    discovery_sources: Mapped[list["CompanyDiscoverySource"]] = relationship(back_populates="company")
    __table_args__ = (
        Index("uq_companies_domain", func.lower(canonical_domain), unique=True, postgresql_where=canonical_domain.is_not(None)),
        Index("ix_companies_name_lower", func.lower(name)),
        Index("uq_companies_key", "company_key", unique=True, postgresql_where=company_key.is_not(None)),
    )


class CompanyDiscoverySource(Base):
    __tablename__ = "company_discovery_sources"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), nullable=False)
    ats_provider: Mapped[str] = mapped_column(Text, nullable=False)
    ats_tenant: Mapped[str] = mapped_column(Text, nullable=False)
    provenance_url: Mapped[str] = mapped_column(Text, nullable=False)
    verification_method: Mapped[str] = mapped_column(Text, nullable=False)
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    company: Mapped[Company] = relationship(back_populates="discovery_sources")
    __table_args__ = (
        UniqueConstraint("company_id", "ats_provider", "ats_tenant", "provenance_url", name="uq_company_discovery_source"),
        CheckConstraint("verification_method IN ('OFFICIAL_CAREERS_PAGE','PUBLIC_ATS_API','MANUAL_EXACT')",
            name="ck_company_source_verification_method"),
        Index("ix_company_source_tenant", "ats_provider", "ats_tenant"),
    )


class Job(TimestampMixin, Base):
    __tablename__ = "jobs"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), nullable=False)
    ats_provider: Mapped[str | None] = mapped_column(Text)
    external_requisition_id: Mapped[str | None] = mapped_column(Text)
    canonical_url: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    location_text: Mapped[str | None] = mapped_column(Text)
    country_code: Mapped[str | None] = mapped_column(String(2))
    city: Mapped[str | None] = mapped_column(Text)
    region: Mapped[str | None] = mapped_column(Text)
    work_mode: Mapped[str] = mapped_column(Text, default="UNKNOWN")
    india_eligibility: Mapped[str] = mapped_column(Text, default="UNVERIFIED")
    employment_type: Mapped[str] = mapped_column(Text, default="UNKNOWN")
    seniority: Mapped[str | None] = mapped_column(Text)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at_source: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    current_status: Mapped[str] = mapped_column(Text, default="UNVERIFIED")
    current_application_available: Mapped[bool] = mapped_column(Boolean, default=False)
    consecutive_missing_complete_scans: Mapped[int] = mapped_column(Integer, default=0)
    company: Mapped[Company] = relationship(back_populates="jobs")
    snapshots: Mapped[list["JobSnapshot"]] = relationship(back_populates="job")
    reviews: Mapped[list["JobReview"]] = relationship(back_populates="job")
    __table_args__ = (
        Index("uq_jobs_exact_req", "company_id", "ats_provider", "external_requisition_id", unique=True,
              postgresql_where=(ats_provider.is_not(None) & external_requisition_id.is_not(None))),
        Index("uq_jobs_canonical_url", "canonical_url", unique=True),
        CheckConstraint("work_mode IN ('ONSITE','HYBRID','REMOTE','UNKNOWN')", name="ck_jobs_work_mode"),
        CheckConstraint("india_eligibility IN ('VERIFIED_INDIA','VERIFIED_INDIA_REMOTE','NOT_INDIA_ELIGIBLE','UNVERIFIED')", name="ck_jobs_india_eligibility"),
        CheckConstraint("employment_type IN ('FULL_TIME','CONTRACT','INTERNSHIP','PART_TIME','UNKNOWN')", name="ck_jobs_employment_type"),
        CheckConstraint("current_status IN ('OPEN','CLOSED','DISAPPEARED','TECHNICALLY_UNVERIFIABLE','REDIRECTED','UNVERIFIED','POSSIBLE_GHOST','EVERGREEN')", name="ck_jobs_status"),
    )


class JobReview(TimestampMixin, Base):
    __tablename__ = "job_reviews"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id"), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    engineering_match: Mapped[int | None] = mapped_column(Integer)
    stack_match: Mapped[int | None] = mapped_column(Integer)
    transition_value: Mapped[int | None] = mapped_column(Integer)
    opportunity_quality: Mapped[int | None] = mapped_column(Integer)
    interview_probability: Mapped[int | None] = mapped_column(Integer)
    decision: Mapped[str] = mapped_column(Text, default="RESEARCH")
    priority: Mapped[str] = mapped_column(Text, default="P2")
    matches: Mapped[list] = mapped_column(JSON, default=list)
    gaps: Mapped[list] = mapped_column(JSON, default=list)
    ats_risks: Mapped[list] = mapped_column(JSON, default=list)
    rationale: Mapped[str | None] = mapped_column(Text)
    next_action: Mapped[str | None] = mapped_column(Text)
    next_action_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    assessed_by: Mapped[str] = mapped_column(Text, default="MANUAL")
    job: Mapped[Job] = relationship(back_populates="reviews")
    __table_args__ = (
        CheckConstraint("decision IN ('RESEARCH','APPLY','REFERRAL_FIRST','WATCH','SKIP')", name="ck_job_reviews_decision"),
        CheckConstraint("priority IN ('P0','P1','P2','P3')", name="ck_job_reviews_priority"),
        CheckConstraint("engineering_match IS NULL OR engineering_match BETWEEN 0 AND 100", name="ck_review_engineering_score"),
        CheckConstraint("stack_match IS NULL OR stack_match BETWEEN 0 AND 100", name="ck_review_stack_score"),
        CheckConstraint("transition_value IS NULL OR transition_value BETWEEN 0 AND 100", name="ck_review_transition_score"),
        CheckConstraint("opportunity_quality IS NULL OR opportunity_quality BETWEEN 0 AND 100", name="ck_review_quality_score"),
        CheckConstraint("interview_probability IS NULL OR interview_probability BETWEEN 0 AND 100", name="ck_review_probability_score"),
        Index("ix_job_reviews_decision_priority", "decision", "priority"),
        Index("ix_job_reviews_next_action", "next_action_at"),
        Index("uq_job_reviews_user_job", "user_id", "job_id", unique=True,
              postgresql_where=user_id.is_not(None)),
    )


class ResumeVersion(TimestampMixin, Base):
    __tablename__ = "resume_versions"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(Text, nullable=False)
    target: Mapped[str] = mapped_column(Text, nullable=False)
    file_path: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    __table_args__ = (Index("uq_resume_versions_user_name", "user_id", "name", unique=True,
                            postgresql_where=user_id.is_not(None)),)


class JobSnapshot(Base):
    __tablename__ = "job_snapshots"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id"), nullable=False)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    source_host: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    location_text: Mapped[str | None] = mapped_column(Text)
    description_text: Mapped[str] = mapped_column(Text, nullable=False)
    apply_available: Mapped[bool] = mapped_column(Boolean, nullable=False)
    india_eligibility: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_payload: Mapped[dict | None] = mapped_column(JSON)
    job: Mapped[Job] = relationship(back_populates="snapshots")
    __table_args__ = (UniqueConstraint("job_id", "content_hash", name="uq_job_snapshots_hash"),)


class DiscoveredCandidate(Base):
    __tablename__ = "discovered_candidates"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    discovered_url: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_url: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    discovered_title: Mapped[str | None] = mapped_column(Text)
    discovered_company: Mapped[str | None] = mapped_column(Text)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    promoted_job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("jobs.id"))
    disposition: Mapped[str] = mapped_column(Text, nullable=False, default="NEW")
    disposition_reason: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    __table_args__ = (
        CheckConstraint("disposition IN ('NEW','REVIEW','REJECTED','PROMOTED','UNSUPPORTED')",
            name="ck_discovered_candidates_disposition"),
        Index("ix_discovered_candidates_disposition", "disposition", "last_seen_at"),
    )


class CandidateSourceOccurrence(Base):
    __tablename__ = "candidate_source_occurrences"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    scan_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("scan_runs.id"), nullable=False)
    candidate_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("discovered_candidates.id"), nullable=False)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (
        UniqueConstraint("scan_run_id", "candidate_id", "channel", name="uq_candidate_source_occurrence"),
        Index("ix_candidate_source_channel_time", "channel", "discovered_at"),
    )


class ScanRun(Base):
    __tablename__ = "scan_runs"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(Text, nullable=False)
    scan_version: Mapped[str] = mapped_column(Text, nullable=False)
    candidate_count: Mapped[int] = mapped_column(Integer, default=0)
    verified_count: Mapped[int] = mapped_column(Integer, default=0)
    recommended_count: Mapped[int] = mapped_column(Integer, default=0)
    metadata_json: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="RUNNING")
    error_message: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        CheckConstraint("source IN ('CHATGPT','LOCAL_SCANNER','MANUAL','CODEX','OTHER')", name="ck_scan_runs_source"),
        CheckConstraint("status IN ('RUNNING','COMPLETED','FAILED')", name="ck_scan_runs_status"),
    )


class ScanJobResult(Base):
    __tablename__ = "scan_job_results"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    scan_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("scan_runs.id"), nullable=False)
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("jobs.id"))
    discovered_candidate_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("discovered_candidates.id"))
    discovered_url: Mapped[str] = mapped_column(Text, nullable=False)
    discovered_title: Mapped[str | None] = mapped_column(Text)
    discovered_company: Mapped[str | None] = mapped_column(Text)
    result: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (UniqueConstraint("scan_run_id", "discovered_url", name="uq_scan_result_url_per_run"),)


class Application(TimestampMixin, Base):
    __tablename__ = "applications"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id"), nullable=False)
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    application_method: Mapped[str] = mapped_column(Text, nullable=False)
    resume_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("resume_versions.id"))
    status: Mapped[str] = mapped_column(Text, nullable=False, default="APPLIED")
    referral_person: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (Index("ix_applications_job", "job_id"), Index("ix_applications_user", "user_id"))


class ApplicationEvent(Base):
    __tablename__ = "application_events"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("applications.id"), nullable=False)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[str | None] = mapped_column(Text)
    metadata_json: Mapped[dict] = mapped_column("metadata", JSON, default=dict)


class JobEmailNotification(TimestampMixin, Base):
    __tablename__ = "job_email_notifications"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id"), nullable=False)
    recipient: Mapped[str] = mapped_column(Text, nullable=False)
    notification_type: Mapped[str] = mapped_column(Text, nullable=False, default="DIRECT_APPLY")
    status: Mapped[str] = mapped_column(Text, nullable=False, default="SENT")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        UniqueConstraint("job_id", "recipient", "notification_type", name="uq_job_email_notification"),
        CheckConstraint("status IN ('SENT','FAILED')", name="ck_job_email_notification_status"),
        Index("ix_job_email_notification_recipient_status", "recipient", "status"),
    )


class CrawlRun(Base):
    __tablename__ = "crawl_runs"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, default="RUNNING")
    metrics_json: Mapped[dict] = mapped_column("metrics", JSON, default=dict)
    __table_args__ = (CheckConstraint("status IN ('RUNNING','COMPLETED','PARTIAL','FAILED')", name="ck_crawl_runs_status"),)


class CrawlQueueItem(TimestampMixin, Base):
    __tablename__ = "crawl_queue"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), nullable=False, unique=True)
    ats_provider: Mapped[str] = mapped_column(Text, nullable=False)
    ats_tenant: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=100)
    status: Mapped[str] = mapped_column(Text, default="PENDING")
    next_scan_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_owner: Mapped[str | None] = mapped_column(Text)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cursor_state: Mapped[dict] = mapped_column(JSON, default=dict)
    consecutive_no_match: Mapped[int] = mapped_column(Integer, default=0)
    last_result: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        CheckConstraint("status IN ('PENDING','IN_PROGRESS','SCANNED','BLOCKED_RETRY','EXHAUSTED_NO_MATCH','DISABLED')", name="ck_crawl_queue_status"),
        Index("ix_crawl_queue_claim", "status", "next_scan_after", "priority"),
        Index("uq_crawl_queue_provider_tenant", "ats_provider", "ats_tenant", unique=True),
    )


class RawJobObservation(Base):
    __tablename__ = "raw_job_observations"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    crawl_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("crawl_runs.id"), nullable=False)
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), nullable=False)
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("jobs.id"))
    source_channel: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    ats_provider: Mapped[str] = mapped_column(Text, nullable=False)
    external_requisition_id: Mapped[str] = mapped_column(Text, nullable=False)
    title_raw: Mapped[str] = mapped_column(Text, nullable=False)
    location_raw: Mapped[str | None] = mapped_column(Text)
    description_raw: Mapped[str] = mapped_column(Text, nullable=False)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    application_url: Mapped[str] = mapped_column(Text, nullable=False)
    raw_payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    __table_args__ = (
        UniqueConstraint("crawl_run_id", "company_id", "ats_provider", "external_requisition_id", name="uq_raw_observation_per_run"),
        Index("ix_raw_observation_identity", "company_id", "ats_provider", "external_requisition_id"),
    )


class DiscoverySourceOccurrence(Base):
    __tablename__ = "discovery_source_occurrences"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    crawl_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("crawl_runs.id"), nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id"), nullable=False)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    official_url_resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    exact_req_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    __table_args__ = (
        UniqueConstraint("crawl_run_id", "job_id", "channel", "source_url", name="uq_discovery_occurrence"),
        Index("ix_discovery_source_job", "job_id", "channel"),
    )


class VerificationAttempt(Base):
    __tablename__ = "verification_attempts"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id"), nullable=False)
    crawl_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("crawl_runs.id"))
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer)
    resolved_url: Mapped[str | None] = mapped_column(Text)
    exact_requisition_present: Mapped[bool] = mapped_column(Boolean, default=False)
    application_available: Mapped[bool] = mapped_column(Boolean, default=False)
    india_eligibility: Mapped[str] = mapped_column(Text, nullable=False)
    failure_class: Mapped[str | None] = mapped_column(Text)
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)
    __table_args__ = (
        CheckConstraint("status IN ('PASS','FAIL','TECHNICALLY_UNVERIFIABLE')", name="ck_verification_status"),
        Index("ix_verification_job_time", "job_id", "verified_at"),
        Index("ix_verification_run", "crawl_run_id"),
    )


class JobStateEvent(Base):
    __tablename__ = "job_state_events"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id"), nullable=False)
    crawl_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("crawl_runs.id"), nullable=False)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    previous_content_hash: Mapped[str | None] = mapped_column(String(64))
    content_hash: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        CheckConstraint("event_type IN ('NEW','CHANGED','STILL_OPEN','CLOSED','DISAPPEARED','TECHNICALLY_UNVERIFIABLE')", name="ck_job_state_event_type"),
        UniqueConstraint("job_id", "crawl_run_id", "event_type", name="uq_job_state_event_per_run"),
    )


class CrawlAttempt(Base):
    __tablename__ = "crawl_attempts"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    crawl_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("crawl_runs.id"), nullable=False)
    queue_item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("crawl_queue.id"), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, default="RUNNING")
    pages_completed: Mapped[int] = mapped_column(Integer, default=0)
    raw_occurrences: Mapped[int] = mapped_column(Integer, default=0)
    new_jobs: Mapped[int] = mapped_column(Integer, default=0)
    changed_jobs: Mapped[int] = mapped_column(Integer, default=0)
    failure_class: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        CheckConstraint("status IN ('RUNNING','COMPLETED','PARTIAL','FAILED')", name="ck_crawl_attempts_status"),
        Index("ix_crawl_attempt_run", "crawl_run_id"),
    )


class OperationJob(Base):
    __tablename__ = "operation_jobs"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    operation_type: Mapped[str] = mapped_column(Text, nullable=False)
    dedupe_key: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="QUEUED")
    payload_json: Mapped[dict] = mapped_column("payload", JSON, nullable=False, default=dict)
    result_json: Mapped[dict] = mapped_column("result", JSON, nullable=False, default=dict)
    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    worker_id: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        CheckConstraint("operation_type IN ('DAILY_RUN','VERIFY_JOB')", name="ck_operation_jobs_type"),
        CheckConstraint("status IN ('QUEUED','RUNNING','SUCCEEDED','FAILED')", name="ck_operation_jobs_status"),
        Index("ix_operation_jobs_claim", "status", "requested_at"),
        Index("uq_operation_jobs_active_key", "operation_type", "dedupe_key", unique=True,
            postgresql_where=status.in_(("QUEUED", "RUNNING"))),
    )

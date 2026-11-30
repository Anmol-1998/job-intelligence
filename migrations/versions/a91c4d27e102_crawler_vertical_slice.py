"""crawler vertical slice

Revision ID: a91c4d27e102
Revises: 600a038dd294
"""
from alembic import op
import sqlalchemy as sa

revision = "a91c4d27e102"
down_revision = "600a038dd294"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_jobs_status", "jobs", type_="check")
    op.create_check_constraint("ck_jobs_status", "jobs", "current_status IN ('OPEN','CLOSED','DISAPPEARED','TECHNICALLY_UNVERIFIABLE','REDIRECTED','UNVERIFIED','POSSIBLE_GHOST','EVERGREEN')")
    op.create_table("crawl_runs",
        sa.Column("id", sa.UUID(), primary_key=True), sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)), sa.Column("status", sa.Text(), nullable=False),
        sa.Column("metrics", sa.JSON(), nullable=False),
        sa.CheckConstraint("status IN ('RUNNING','COMPLETED','PARTIAL','FAILED')", name="ck_crawl_runs_status"))
    op.create_table("crawl_queue",
        sa.Column("id", sa.UUID(), primary_key=True), sa.Column("company_id", sa.UUID(), sa.ForeignKey("companies.id"), nullable=False, unique=True),
        sa.Column("ats_provider", sa.Text(), nullable=False), sa.Column("ats_tenant", sa.Text(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False), sa.Column("status", sa.Text(), nullable=False),
        sa.Column("next_scan_after", sa.DateTime(timezone=True)), sa.Column("lease_owner", sa.Text()),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)), sa.Column("cursor_state", sa.JSON(), nullable=False),
        sa.Column("consecutive_no_match", sa.Integer(), nullable=False), sa.Column("last_result", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('PENDING','IN_PROGRESS','SCANNED','BLOCKED_RETRY','EXHAUSTED_NO_MATCH','DISABLED')", name="ck_crawl_queue_status"))
    op.create_index("ix_crawl_queue_claim", "crawl_queue", ["status", "next_scan_after", "priority"])
    op.create_table("raw_job_observations",
        sa.Column("id", sa.UUID(), primary_key=True), sa.Column("crawl_run_id", sa.UUID(), sa.ForeignKey("crawl_runs.id"), nullable=False),
        sa.Column("company_id", sa.UUID(), sa.ForeignKey("companies.id"), nullable=False), sa.Column("job_id", sa.UUID(), sa.ForeignKey("jobs.id")),
        sa.Column("source_channel", sa.Text(), nullable=False), sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("ats_provider", sa.Text(), nullable=False), sa.Column("external_requisition_id", sa.Text(), nullable=False),
        sa.Column("title_raw", sa.Text(), nullable=False), sa.Column("location_raw", sa.Text()),
        sa.Column("description_raw", sa.Text(), nullable=False), sa.Column("posted_at", sa.DateTime(timezone=True)),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False), sa.Column("application_url", sa.Text(), nullable=False),
        sa.Column("raw_payload", sa.JSON(), nullable=False), sa.Column("content_hash", sa.String(64), nullable=False),
        sa.UniqueConstraint("crawl_run_id", "company_id", "ats_provider", "external_requisition_id", name="uq_raw_observation_per_run"))
    op.create_index("ix_raw_observation_identity", "raw_job_observations", ["company_id", "ats_provider", "external_requisition_id"])
    op.create_table("job_state_events",
        sa.Column("id", sa.UUID(), primary_key=True), sa.Column("job_id", sa.UUID(), sa.ForeignKey("jobs.id"), nullable=False),
        sa.Column("crawl_run_id", sa.UUID(), sa.ForeignKey("crawl_runs.id"), nullable=False), sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False), sa.Column("previous_content_hash", sa.String(64)),
        sa.Column("content_hash", sa.String(64)), sa.Column("reason", sa.Text()),
        sa.CheckConstraint("event_type IN ('NEW','CHANGED','STILL_OPEN','CLOSED','DISAPPEARED','TECHNICALLY_UNVERIFIABLE')", name="ck_job_state_event_type"),
        sa.UniqueConstraint("job_id", "crawl_run_id", "event_type", name="uq_job_state_event_per_run"))


def downgrade() -> None:
    op.drop_table("job_state_events")
    op.drop_index("ix_raw_observation_identity", table_name="raw_job_observations")
    op.drop_table("raw_job_observations")
    op.drop_index("ix_crawl_queue_claim", table_name="crawl_queue")
    op.drop_table("crawl_queue")
    op.drop_table("crawl_runs")
    op.drop_constraint("ck_jobs_status", "jobs", type_="check")
    op.create_check_constraint("ck_jobs_status", "jobs", "current_status IN ('OPEN','CLOSED','REDIRECTED','UNVERIFIED','POSSIBLE_GHOST','EVERGREEN')")

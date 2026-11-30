"""discovery provenance and exact verification"""
from alembic import op
import sqlalchemy as sa

revision = "c24e9b731d55"
down_revision = "b13f8a620c44"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("discovery_source_occurrences",
        sa.Column("id", sa.UUID(), primary_key=True), sa.Column("crawl_run_id", sa.UUID(), sa.ForeignKey("crawl_runs.id"), nullable=False),
        sa.Column("job_id", sa.UUID(), sa.ForeignKey("jobs.id"), nullable=False), sa.Column("channel", sa.Text(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False), sa.Column("discovered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("official_url_resolved", sa.Boolean(), nullable=False), sa.Column("exact_req_verified", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("crawl_run_id", "job_id", "channel", "source_url", name="uq_discovery_occurrence"))
    op.create_index("ix_discovery_source_job", "discovery_source_occurrences", ["job_id", "channel"])
    op.create_table("verification_attempts",
        sa.Column("id", sa.UUID(), primary_key=True), sa.Column("job_id", sa.UUID(), sa.ForeignKey("jobs.id"), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False), sa.Column("status", sa.Text(), nullable=False),
        sa.Column("http_status", sa.Integer()), sa.Column("resolved_url", sa.Text()), sa.Column("exact_requisition_present", sa.Boolean(), nullable=False),
        sa.Column("application_available", sa.Boolean(), nullable=False), sa.Column("india_eligibility", sa.Text(), nullable=False),
        sa.Column("failure_class", sa.Text()), sa.Column("evidence", sa.JSON(), nullable=False),
        sa.CheckConstraint("status IN ('PASS','FAIL','TECHNICALLY_UNVERIFIABLE')", name="ck_verification_status"))
    op.create_index("ix_verification_job_time", "verification_attempts", ["job_id", "verified_at"])


def downgrade() -> None:
    op.drop_index("ix_verification_job_time", table_name="verification_attempts"); op.drop_table("verification_attempts")
    op.drop_index("ix_discovery_source_job", table_name="discovery_source_occurrences"); op.drop_table("discovery_source_occurrences")

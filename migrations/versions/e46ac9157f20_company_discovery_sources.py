"""company discovery sources

Revision ID: e46ac9157f20
Revises: d35fab842e66
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "e46ac9157f20"
down_revision = "d35fab842e66"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("uq_crawl_queue_provider_tenant", "crawl_queue", ["ats_provider", "ats_tenant"], unique=True)
    op.create_table("company_discovery_sources",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ats_provider", sa.Text(), nullable=False),
        sa.Column("ats_tenant", sa.Text(), nullable=False),
        sa.Column("provenance_url", sa.Text(), nullable=False),
        sa.Column("verification_method", sa.Text(), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("verification_method IN ('OFFICIAL_CAREERS_PAGE','PUBLIC_ATS_API','MANUAL_EXACT')",
            name="ck_company_source_verification_method"),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("company_id", "ats_provider", "ats_tenant", "provenance_url",
            name="uq_company_discovery_source"))
    op.create_index("ix_company_source_tenant", "company_discovery_sources", ["ats_provider", "ats_tenant"])


def downgrade() -> None:
    op.drop_index("ix_company_source_tenant", table_name="company_discovery_sources")
    op.drop_table("company_discovery_sources")
    op.drop_index("uq_crawl_queue_provider_tenant", table_name="crawl_queue")

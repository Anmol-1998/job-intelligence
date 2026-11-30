"""verification run provenance

Revision ID: f57bd0268a31
Revises: e46ac9157f20
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "f57bd0268a31"
down_revision = "e46ac9157f20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("verification_attempts", sa.Column("crawl_run_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_verification_attempts_crawl_run", "verification_attempts", "crawl_runs",
        ["crawl_run_id"], ["id"])
    op.create_index("ix_verification_run", "verification_attempts", ["crawl_run_id"])


def downgrade() -> None:
    op.drop_index("ix_verification_run", table_name="verification_attempts")
    op.drop_constraint("fk_verification_attempts_crawl_run", "verification_attempts", type_="foreignkey")
    op.drop_column("verification_attempts", "crawl_run_id")

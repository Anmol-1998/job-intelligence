"""candidate source provenance

Revision ID: i80ea3590d64
Revises: h79df2480c53
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "i80ea3590d64"
down_revision = "h79df2480c53"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("discovered_candidates", sa.Column("disposition", sa.Text(), server_default="NEW", nullable=False))
    op.add_column("discovered_candidates", sa.Column("disposition_reason", sa.Text()))
    op.add_column("discovered_candidates", sa.Column("reviewed_at", sa.DateTime(timezone=True)))
    op.add_column("discovered_candidates", sa.Column("reviewed_by_user_id", postgresql.UUID(as_uuid=True)))
    op.create_foreign_key("fk_discovered_candidate_reviewer", "discovered_candidates", "users", ["reviewed_by_user_id"], ["id"])
    op.create_check_constraint("ck_discovered_candidates_disposition", "discovered_candidates", "disposition IN ('NEW','REVIEW','REJECTED','PROMOTED','UNSUPPORTED')")
    op.create_index("ix_discovered_candidates_disposition", "discovered_candidates", ["disposition", "last_seen_at"])
    op.create_table("candidate_source_occurrences",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("scan_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("candidate_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("discovered_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["scan_run_id"], ["scan_runs.id"]),
        sa.ForeignKeyConstraint(["candidate_id"], ["discovered_candidates.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scan_run_id", "candidate_id", "channel", name="uq_candidate_source_occurrence"))
    op.create_index("ix_candidate_source_channel_time", "candidate_source_occurrences",
        ["channel", "discovered_at"])


def downgrade() -> None:
    op.drop_index("ix_candidate_source_channel_time", table_name="candidate_source_occurrences")
    op.drop_table("candidate_source_occurrences")
    op.drop_index("ix_discovered_candidates_disposition", table_name="discovered_candidates")
    op.drop_constraint("ck_discovered_candidates_disposition", "discovered_candidates", type_="check")
    op.drop_constraint("fk_discovered_candidate_reviewer", "discovered_candidates", type_="foreignkey")
    op.drop_column("discovered_candidates", "reviewed_by_user_id")
    op.drop_column("discovered_candidates", "reviewed_at")
    op.drop_column("discovered_candidates", "disposition_reason")
    op.drop_column("discovered_candidates", "disposition")

"""runner attempts and closure reconciliation"""
from alembic import op
import sqlalchemy as sa

revision = "b13f8a620c44"
down_revision = "a91c4d27e102"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("consecutive_missing_complete_scans", sa.Integer(), nullable=False, server_default="0"))
    op.create_table("crawl_attempts",
        sa.Column("id", sa.UUID(), primary_key=True), sa.Column("crawl_run_id", sa.UUID(), sa.ForeignKey("crawl_runs.id"), nullable=False),
        sa.Column("queue_item_id", sa.UUID(), sa.ForeignKey("crawl_queue.id"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False), sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.Text(), nullable=False), sa.Column("pages_completed", sa.Integer(), nullable=False),
        sa.Column("raw_occurrences", sa.Integer(), nullable=False), sa.Column("new_jobs", sa.Integer(), nullable=False),
        sa.Column("changed_jobs", sa.Integer(), nullable=False), sa.Column("failure_class", sa.Text()), sa.Column("error_message", sa.Text()),
        sa.CheckConstraint("status IN ('RUNNING','COMPLETED','PARTIAL','FAILED')", name="ck_crawl_attempts_status"))
    op.create_index("ix_crawl_attempt_run", "crawl_attempts", ["crawl_run_id"])


def downgrade() -> None:
    op.drop_index("ix_crawl_attempt_run", table_name="crawl_attempts")
    op.drop_table("crawl_attempts")
    op.drop_column("jobs", "consecutive_missing_complete_scans")

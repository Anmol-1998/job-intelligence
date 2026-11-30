"""durable operation jobs

Revision ID: j91fb46a1e75
Revises: i80ea3590d64
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "j91fb46a1e75"
down_revision = "i80ea3590d64"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("operation_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("operation_type", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="QUEUED", nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False), sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("requested_by_user_id", postgresql.UUID(as_uuid=True)),
        sa.Column("requested_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)), sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("worker_id", sa.Text()), sa.Column("error_message", sa.Text()),
        sa.CheckConstraint("operation_type IN ('DAILY_RUN')", name="ck_operation_jobs_type"),
        sa.CheckConstraint("status IN ('QUEUED','RUNNING','SUCCEEDED','FAILED')", name="ck_operation_jobs_status"),
        sa.ForeignKeyConstraint(["requested_by_user_id"], ["users.id"]), sa.PrimaryKeyConstraint("id"))
    op.create_index("ix_operation_jobs_claim", "operation_jobs", ["status", "requested_at"])
    op.create_index("uq_operation_jobs_active_type", "operation_jobs", ["operation_type"], unique=True,
        postgresql_where=sa.text("status IN ('QUEUED','RUNNING')"))


def downgrade() -> None:
    op.drop_index("uq_operation_jobs_active_type", table_name="operation_jobs")
    op.drop_index("ix_operation_jobs_claim", table_name="operation_jobs")
    op.drop_table("operation_jobs")

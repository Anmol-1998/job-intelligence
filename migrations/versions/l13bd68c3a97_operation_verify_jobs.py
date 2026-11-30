"""operation verify jobs

Revision ID: l13bd68c3a97
Revises: k02ac57b2f86
"""
from alembic import op
import sqlalchemy as sa

revision = "l13bd68c3a97"
down_revision = "k02ac57b2f86"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("operation_jobs", sa.Column("dedupe_key", sa.Text(), server_default="daily", nullable=False))
    op.alter_column("operation_jobs", "dedupe_key", server_default=None)
    op.drop_index("uq_operation_jobs_active_type", table_name="operation_jobs")
    op.drop_constraint("ck_operation_jobs_type", "operation_jobs", type_="check")
    op.create_check_constraint("ck_operation_jobs_type", "operation_jobs",
        "operation_type IN ('DAILY_RUN','VERIFY_JOB')")
    op.create_index("uq_operation_jobs_active_key", "operation_jobs", ["operation_type", "dedupe_key"],
        unique=True, postgresql_where=sa.text("status IN ('QUEUED','RUNNING')"))


def downgrade() -> None:
    op.drop_index("uq_operation_jobs_active_key", table_name="operation_jobs")
    op.drop_constraint("ck_operation_jobs_type", "operation_jobs", type_="check")
    op.create_check_constraint("ck_operation_jobs_type", "operation_jobs", "operation_type IN ('DAILY_RUN')")
    op.create_index("uq_operation_jobs_active_type", "operation_jobs", ["operation_type"], unique=True,
        postgresql_where=sa.text("status IN ('QUEUED','RUNNING')"))
    op.drop_column("operation_jobs", "dedupe_key")

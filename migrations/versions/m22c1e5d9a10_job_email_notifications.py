"""durable direct-apply email notification records

Revision ID: m22c1e5d9a10
Revises: l13bd68c3a97
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "m22c1e5d9a10"
down_revision = "l13bd68c3a97"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "job_email_notifications",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("recipient", sa.Text(), nullable=False),
        sa.Column("notification_type", sa.Text(), server_default="DIRECT_APPLY", nullable=False),
        sa.Column("status", sa.Text(), server_default="SENT", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id", "recipient", "notification_type", name="uq_job_email_notification"),
        sa.CheckConstraint("status IN ('SENT','FAILED')", name="ck_job_email_notification_status"),
    )
    op.create_index(
        "ix_job_email_notification_recipient_status",
        "job_email_notifications",
        ["recipient", "status"],
    )


def downgrade() -> None:
    op.drop_index("ix_job_email_notification_recipient_status", table_name="job_email_notifications")
    op.drop_table("job_email_notifications")

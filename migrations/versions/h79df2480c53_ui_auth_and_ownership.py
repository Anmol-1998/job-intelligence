"""UI authentication, roles, and private ownership

Revision ID: h79df2480c53
Revises: g68ce1379b42
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "h79df2480c53"
down_revision = "g68ce1379b42"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("users",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.Text(), nullable=False), sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False), sa.Column("role", sa.Text(), server_default="USER", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("must_change_password", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("session_version", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failed_login_attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("locked_until", sa.DateTime(timezone=True)), sa.Column("last_login_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("role IN ('ADMIN','USER')", name="ck_users_role"), sa.PrimaryKeyConstraint("id"))
    op.create_index("uq_users_email_lower", "users", [sa.text("lower(email)")], unique=True)
    op.create_table("security_audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True)),
        sa.Column("target_user_id", postgresql.UUID(as_uuid=True)),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("metadata", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["target_user_id"], ["users.id"]), sa.PrimaryKeyConstraint("id"))
    op.create_index("ix_security_audit_time", "security_audit_events", ["occurred_at"])
    for table in ("job_reviews", "resume_versions", "applications"):
        op.add_column(table, sa.Column("user_id", postgresql.UUID(as_uuid=True)))
        op.create_foreign_key(f"fk_{table}_user", table, "users", ["user_id"], ["id"])
    op.drop_constraint("job_reviews_job_id_key", "job_reviews", type_="unique")
    op.drop_constraint("resume_versions_name_key", "resume_versions", type_="unique")
    op.create_index("uq_job_reviews_user_job", "job_reviews", ["user_id", "job_id"], unique=True,
                    postgresql_where=sa.text("user_id IS NOT NULL"))
    op.create_index("uq_resume_versions_user_name", "resume_versions", ["user_id", "name"], unique=True,
                    postgresql_where=sa.text("user_id IS NOT NULL"))
    op.create_index("ix_applications_user", "applications", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_applications_user", table_name="applications")
    op.drop_index("uq_resume_versions_user_name", table_name="resume_versions")
    op.drop_index("uq_job_reviews_user_job", table_name="job_reviews")
    op.create_unique_constraint("resume_versions_name_key", "resume_versions", ["name"])
    op.create_unique_constraint("job_reviews_job_id_key", "job_reviews", ["job_id"])
    for table in ("applications", "resume_versions", "job_reviews"):
        op.drop_constraint(f"fk_{table}_user", table, type_="foreignkey")
        op.drop_column(table, "user_id")
    op.drop_index("ix_security_audit_time", table_name="security_audit_events")
    op.drop_table("security_audit_events")
    op.drop_index("uq_users_email_lower", table_name="users")
    op.drop_table("users")

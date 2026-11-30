"""stakeholder decision workspace

Revision ID: g68ce1379b42
Revises: f57bd0268a31
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "g68ce1379b42"
down_revision = "f57bd0268a31"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("job_reviews",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("engineering_match", sa.Integer()), sa.Column("stack_match", sa.Integer()),
        sa.Column("transition_value", sa.Integer()), sa.Column("opportunity_quality", sa.Integer()),
        sa.Column("interview_probability", sa.Integer()),
        sa.Column("decision", sa.Text(), server_default="RESEARCH", nullable=False),
        sa.Column("priority", sa.Text(), server_default="P2", nullable=False),
        sa.Column("matches", sa.JSON(), nullable=False), sa.Column("gaps", sa.JSON(), nullable=False),
        sa.Column("ats_risks", sa.JSON(), nullable=False), sa.Column("rationale", sa.Text()),
        sa.Column("next_action", sa.Text()), sa.Column("next_action_at", sa.DateTime(timezone=True)),
        sa.Column("assessed_by", sa.Text(), server_default="MANUAL", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("decision IN ('RESEARCH','APPLY','REFERRAL_FIRST','WATCH','SKIP')", name="ck_job_reviews_decision"),
        sa.CheckConstraint("priority IN ('P0','P1','P2','P3')", name="ck_job_reviews_priority"),
        sa.CheckConstraint("engineering_match IS NULL OR engineering_match BETWEEN 0 AND 100", name="ck_review_engineering_score"),
        sa.CheckConstraint("stack_match IS NULL OR stack_match BETWEEN 0 AND 100", name="ck_review_stack_score"),
        sa.CheckConstraint("transition_value IS NULL OR transition_value BETWEEN 0 AND 100", name="ck_review_transition_score"),
        sa.CheckConstraint("opportunity_quality IS NULL OR opportunity_quality BETWEEN 0 AND 100", name="ck_review_quality_score"),
        sa.CheckConstraint("interview_probability IS NULL OR interview_probability BETWEEN 0 AND 100", name="ck_review_probability_score"),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"]), sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("job_id"))
    op.create_index("ix_job_reviews_decision_priority", "job_reviews", ["decision", "priority"])
    op.create_index("ix_job_reviews_next_action", "job_reviews", ["next_action_at"])
    op.create_table("resume_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("name", sa.Text(), nullable=False),
        sa.Column("target", sa.Text(), nullable=False), sa.Column("file_path", sa.Text()), sa.Column("notes", sa.Text()),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("name"))
    op.create_foreign_key("fk_applications_resume_version", "applications", "resume_versions",
        ["resume_version_id"], ["id"])


def downgrade() -> None:
    op.drop_constraint("fk_applications_resume_version", "applications", type_="foreignkey")
    op.drop_table("resume_versions")
    op.drop_index("ix_job_reviews_next_action", table_name="job_reviews")
    op.drop_index("ix_job_reviews_decision_priority", table_name="job_reviews")
    op.drop_table("job_reviews")

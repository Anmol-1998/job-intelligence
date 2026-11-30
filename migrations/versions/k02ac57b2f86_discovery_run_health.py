"""discovery run health

Revision ID: k02ac57b2f86
Revises: j91fb46a1e75
"""
from alembic import op
import sqlalchemy as sa

revision = "k02ac57b2f86"
down_revision = "j91fb46a1e75"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("scan_runs", sa.Column("status", sa.Text(), server_default="RUNNING", nullable=False))
    op.add_column("scan_runs", sa.Column("error_message", sa.Text()))
    op.create_check_constraint("ck_scan_runs_status", "scan_runs", "status IN ('RUNNING','COMPLETED','FAILED')")
    op.execute("UPDATE scan_runs SET status = CASE WHEN finished_at IS NULL THEN 'RUNNING' ELSE 'COMPLETED' END")


def downgrade() -> None:
    op.drop_constraint("ck_scan_runs_status", "scan_runs", type_="check")
    op.drop_column("scan_runs", "error_message")
    op.drop_column("scan_runs", "status")

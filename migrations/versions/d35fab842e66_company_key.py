"""canonical staging company key"""
from alembic import op
import sqlalchemy as sa

revision = "d35fab842e66"
down_revision = "c24e9b731d55"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("companies", sa.Column("company_key", sa.Text()))
    op.create_index("uq_companies_key", "companies", ["company_key"], unique=True, postgresql_where=sa.text("company_key IS NOT NULL"))


def downgrade() -> None:
    op.drop_index("uq_companies_key", table_name="companies"); op.drop_column("companies", "company_key")

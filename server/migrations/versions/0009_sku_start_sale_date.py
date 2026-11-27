"""Record a nullable per-SKU start-of-sale date without inventing historical dates."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0009_sku_start_sale_date"
down_revision = "0008_document_queue"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Older migrations create tables from current ORM metadata, which may already include this column.
    if "start_sale_date" not in {column["name"] for column in inspect(op.get_bind()).get_columns("skus")}:
        op.add_column("skus", sa.Column("start_sale_date", sa.Date(), nullable=True))


def downgrade() -> None:
    if "start_sale_date" in {column["name"] for column in inspect(op.get_bind()).get_columns("skus")}:
        op.drop_column("skus", "start_sale_date")

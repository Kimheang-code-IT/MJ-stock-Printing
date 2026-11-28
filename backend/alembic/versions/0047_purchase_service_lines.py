"""Purchase SERVICE lines (business decision 2026-11).

A purchase/purchase-draft line may now be a manual SERVICE row: no product,
just a description and an amount (cost line only — no stock movement, excluded
from returns). Makes `stock_transaction_items.product_id` nullable and adds the
`description` column.

Downgrade deletes service rows and restores the NOT NULL constraint.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0047_purchase_service_lines"
down_revision: str | None = "0046_remove_batches_fifo_expiry"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "stock_transaction_items",
        sa.Column("description", sa.String(255), nullable=True),
    )
    op.alter_column(
        "stock_transaction_items",
        "product_id",
        existing_type="uuid",
        nullable=True,
    )


def downgrade() -> None:
    op.execute("DELETE FROM stock_transaction_items WHERE product_id IS NULL")
    op.alter_column(
        "stock_transaction_items",
        "product_id",
        existing_type="uuid",
        nullable=False,
    )
    op.drop_column("stock_transaction_items", "description")

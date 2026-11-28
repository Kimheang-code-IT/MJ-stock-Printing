"""POS manual SERVICE lines (business decision 2026-11).

A POS sale line may now be a manual service: free-text description + amount,
no product and no stock movement. Makes `sale_items.product_id` and
`sale_return_items.product_id` nullable so those rows can be stored and
returned without touching inventory.

Downgrade deletes the service rows and restores the NOT NULL constraints.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0048_sale_service_lines"
down_revision: str | None = "0047_purchase_service_lines"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "sale_items",
        "product_id",
        existing_type="uuid",
        nullable=True,
    )
    op.alter_column(
        "sale_return_items",
        "product_id",
        existing_type="uuid",
        nullable=True,
    )


def downgrade() -> None:
    op.execute("DELETE FROM sale_return_items WHERE product_id IS NULL")
    op.execute("DELETE FROM sale_items WHERE product_id IS NULL")
    op.alter_column(
        "sale_return_items",
        "product_id",
        existing_type="uuid",
        nullable=False,
    )
    op.alter_column(
        "sale_items",
        "product_id",
        existing_type="uuid",
        nullable=False,
    )

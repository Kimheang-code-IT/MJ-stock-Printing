"""Remove the inventory batch/lot + FIFO + expiration-tracking subsystem
(business decision 2026-11).

The optional second-generation batch feature (migration 0042) is withdrawn:

- `stock_batch_allocations` (append-only take-out ledger)
- `stock_batches` (received lots with FIFO/expiry)
- `stock_transaction_items.batch_no / expiration_date / received_date`
  (purchase-line batch metadata)
- the `inventory` system_settings group (fifo_enabled, expiration_tracking,
  warning days, manual batch selection) and the unused
  `stock.batch_correct` / `stock.batch_select` permission rows

POS sellable quantity was already enforced against `stock_balances`
(`apply_stock_movement`); removing batches leaves availability, costing
(moving-average) and every report unchanged. `docs/06` describes the removed
design; the feature is no longer implemented.

Downgrade restores the empty structures (data is NOT restored; use the backup
taken before this migration for batch history).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0046_remove_batches_fifo_expiry"
down_revision: str | None = "0045_remove_accounting_ledger"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("DELETE FROM system_settings WHERE group_name = 'inventory'")
    op.execute(
        "DELETE FROM permissions WHERE code IN ('stock.batch_correct', 'stock.batch_select')"
    )
    op.drop_table("stock_batch_allocations")
    op.drop_table("stock_batches")
    op.drop_column("stock_transaction_items", "received_date")
    op.drop_column("stock_transaction_items", "expiration_date")
    op.drop_column("stock_transaction_items", "batch_no")


def downgrade() -> None:
    op.add_column(
        "stock_transaction_items",
        sa.Column("batch_no", sa.String(100), nullable=True),
    )
    op.add_column(
        "stock_transaction_items",
        sa.Column("expiration_date", sa.Date(), nullable=True),
    )
    op.add_column(
        "stock_transaction_items",
        sa.Column("received_date", sa.Date(), nullable=True),
    )

    op.create_table(
        "stock_batches",
        sa.Column("id", sa.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "product_id",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("products.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("source_type", sa.String(20), nullable=False, server_default="PURCHASE"),
        sa.Column(
            "stock_transaction_id",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("stock_transactions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("batch_no", sa.String(100), nullable=True),
        sa.Column("received_date", sa.Date(), nullable=True),
        sa.Column("expiration_date", sa.Date(), nullable=True),
        sa.Column("unit_cost", sa.Numeric(18, 2), nullable=True),
        sa.Column("quantity", sa.Numeric(18, 4), nullable=False, server_default="0"),
        sa.Column("status", sa.String(20), nullable=False, server_default="ACTIVE"),
        sa.Column(
            "created_by",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("quantity >= 0", name="ck_stock_batches_quantity_nonnegative"),
    )
    op.create_index("ix_stock_batches_product_id", "stock_batches", ["product_id"])
    op.create_index("ix_stock_batches_expiration_date", "stock_batches", ["expiration_date"])

    op.create_table(
        "stock_batch_allocations",
        sa.Column("id", sa.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "batch_id",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("stock_batches.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("quantity", sa.Numeric(18, 4), nullable=False),
        sa.Column("reference_type", sa.String(30), nullable=False),
        sa.Column("reference_id", sa.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "sale_id",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("sales.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "created_by",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_stock_batch_allocations_batch_id", "stock_batch_allocations", ["batch_id"])
    op.create_index("ix_stock_batch_allocations_sale_id", "stock_batch_allocations", ["sale_id"])

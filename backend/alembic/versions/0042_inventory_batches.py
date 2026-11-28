"""Inventory batches: optional FIFO allocation + expiration-date tracking.

Additive only (docs/04, docs/06 — inventory settings):

- `stock_transaction_items` gains optional batch metadata captured on the
  purchase line (drafts persist it; confirmation turns it into batches).
- `stock_batches` is the remaining-quantity lot ledger (PostgreSQL source of
  truth next to the aggregate `stock_balances`).
- `stock_batch_allocations` is an append-only ledger of every batch movement
  (sale allocation, release, return, damage) for traceability.

Nothing here changes existing behavior until the `inventory.*` settings are
enabled; historical rows are untouched.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0042_inventory_batches"
down_revision: str | None = "0041_draft_tender_reversal"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ------------------------------------ purchase line batch metadata (drafts)
    op.add_column("stock_transaction_items", sa.Column("batch_no", sa.String(100), nullable=True))
    op.add_column("stock_transaction_items", sa.Column("expiration_date", sa.Date(), nullable=True))
    op.add_column("stock_transaction_items", sa.Column("received_date", sa.Date(), nullable=True))

    # --------------------------------------------------------- batch ledger
    op.create_table(
        "stock_batches",
        sa.Column("id", sa.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "product_id",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("products.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        # Where the batch came from: PURCHASE | OPENING | ADJUSTMENT.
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
        # Cost snapshot in the document currency of the source purchase.
        sa.Column("unit_cost", sa.Numeric(18, 2), nullable=True),
        # Remaining sellable quantity — maintained with row locks in the same
        # transaction as the stock movement it mirrors.
        sa.Column("quantity", sa.Numeric(18, 4), nullable=False, server_default="0"),
        # ACTIVE | BLOCKED | EXHAUSTED | VOID (edited purchase).
        sa.Column("status", sa.String(20), nullable=False, server_default="ACTIVE"),
        sa.Column(
            "created_by",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_stock_batches_product_id", "stock_batches", ["product_id"])
    op.create_index("ix_stock_batches_expiration_date", "stock_batches", ["expiration_date"])

    # ------------------------------------- append-only allocation ledger
    op.create_table(
        "stock_batch_allocations",
        sa.Column("id", sa.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "batch_id",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("stock_batches.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        # Signed: positive = taken out (sale/damage/return), negative = given
        # back (release on sale return / correction).
        sa.Column("quantity", sa.Numeric(18, 4), nullable=False),
        # SALE | SALE_RETURN | PURCHASE_RETURN | DAMAGE | ADJUSTMENT | OPENING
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


def downgrade() -> None:
    op.drop_index("ix_stock_batch_allocations_sale_id", table_name="stock_batch_allocations")
    op.drop_index("ix_stock_batch_allocations_batch_id", table_name="stock_batch_allocations")
    op.drop_table("stock_batch_allocations")
    op.drop_index("ix_stock_batches_expiration_date", table_name="stock_batches")
    op.drop_index("ix_stock_batches_product_id", table_name="stock_batches")
    op.drop_table("stock_batches")
    op.drop_column("stock_transaction_items", "received_date")
    op.drop_column("stock_transaction_items", "expiration_date")
    op.drop_column("stock_transaction_items", "batch_no")

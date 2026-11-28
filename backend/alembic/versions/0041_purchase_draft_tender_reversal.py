"""Purchase draft lifecycle, cross-currency tenders and payment reversals.

Phase 1 (docs/04 purchase lifecycle):
`stock_transactions` already had `status` / `confirmed_by` / `idempotency_key`,
so drafts only need cancel evidence: who cancelled a DRAFT, when, and why.
Confirmed documents keep their posting facts untouched.

Phase 2 (docs/05 payment rules): a payment may be tendered in a different
currency than the document it settles (1 USD = X KHR). `amount` keeps its
existing meaning (amount applied in the DOCUMENT currency) so historical rows
and every report stay valid; the new columns record the tender snapshot:

    document_currency  - currency of the settled document (frozen)
    tendered_currency  - currency of the money that actually moved
    tendered_amount    - amount in `tendered_currency`
    exchange_rate      - KHR per 1 USD frozen at payment time (existing)

Phase 3 (docs/05 immutable payments): a reversal never edits or deletes the
original row. It marks the original (`reversed_at` / `reversed_by` /
`reversal_reason`) and posts ONE compensating negative row that points back
through `reversal_of_id`.

Additive only: existing rows are backfilled from their own snapshot.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0041_draft_tender_reversal"
down_revision: str | None = "0040_payment_currency"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ------------------------------------------------- purchase draft lifecycle
    op.add_column("stock_transactions", sa.Column("cancel_reason", sa.Text(), nullable=True))
    op.add_column(
        "stock_transactions",
        sa.Column(
            "draft_paid_amount",
            sa.Numeric(18, 2),
            nullable=False,
            server_default="0.00",
        ),
    )
    op.add_column(
        "stock_transactions", sa.Column("draft_payment_method", sa.String(30), nullable=True)
    )
    op.add_column(
        "stock_transactions", sa.Column("cancelled_by", sa.UUID(as_uuid=True), nullable=True)
    )
    op.add_column(
        "stock_transactions",
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "stock_transactions_cancelled_by_fkey",
        "stock_transactions",
        "users",
        ["cancelled_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_stock_transactions_status", "stock_transactions", ["status"], unique=False
    )

    # ------------------------------------------ cross-currency tender snapshot
    op.add_column("payments", sa.Column("document_currency", sa.String(3), nullable=True))
    op.add_column("payments", sa.Column("tendered_currency", sa.String(3), nullable=True))
    op.add_column("payments", sa.Column("tendered_amount", sa.Numeric(18, 2), nullable=True))

    # ------------------------------------------------------ payment reversal
    op.add_column(
        "payments", sa.Column("reversal_of_id", sa.UUID(as_uuid=True), nullable=True)
    )
    op.add_column(
        "payments", sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("payments", sa.Column("reversed_by", sa.UUID(as_uuid=True), nullable=True))
    op.add_column("payments", sa.Column("reversal_reason", sa.Text(), nullable=True))
    op.create_foreign_key(
        "payments_reversal_of_id_fkey",
        "payments",
        "payments",
        ["reversal_of_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "payments_reversed_by_fkey",
        "payments",
        "users",
        ["reversed_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_payments_reversal_of_id", "payments", ["reversal_of_id"], unique=False
    )

    # Backfill the tender snapshot from the existing document-currency fields:
    # historical payments were always tendered in their document currency.
    op.execute(
        """
        UPDATE payments
        SET document_currency = COALESCE(currency, 'USD'),
            tendered_currency = COALESCE(currency, 'USD'),
            tendered_amount = amount
        WHERE document_currency IS NULL
        """
    )


def downgrade() -> None:
    op.drop_index("ix_payments_reversal_of_id", table_name="payments")
    op.drop_constraint("payments_reversed_by_fkey", "payments", type_="foreignkey")
    op.drop_constraint("payments_reversal_of_id_fkey", "payments", type_="foreignkey")
    op.drop_column("payments", "reversal_reason")
    op.drop_column("payments", "reversed_by")
    op.drop_column("payments", "reversed_at")
    op.drop_column("payments", "reversal_of_id")
    op.drop_column("payments", "tendered_amount")
    op.drop_column("payments", "tendered_currency")
    op.drop_column("payments", "document_currency")

    op.drop_index("ix_stock_transactions_status", table_name="stock_transactions")
    op.drop_constraint(
        "stock_transactions_cancelled_by_fkey", "stock_transactions", type_="foreignkey"
    )
    op.drop_column("stock_transactions", "cancelled_at")
    op.drop_column("stock_transactions", "cancelled_by")
    op.drop_column("stock_transactions", "cancel_reason")
    op.drop_column("stock_transactions", "draft_payment_method")
    op.drop_column("stock_transactions", "draft_paid_amount")

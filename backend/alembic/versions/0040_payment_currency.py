"""Payment currency snapshots + checkout/purchase idempotency keys.

Phase 1 (docs/05-finance-payments-periods.md §Central payment engine):
every immutable payment row records the tender currency and the
KHR-per-USD rate frozen at payment time — currency is no longer inferred
through sale/debt links. Additive backfill from the linked documents.

Phase 1 (docs/03-pos-sales-invoices.md §POS, docs/04 §purchase lifecycle):
client idempotency keys on `sales` and `stock_transactions` so a retried
checkout / purchase confirmation returns the original document instead of
posting twice (row locks + unique keys; spec §7 concurrency standards).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0040_payment_currency"
down_revision: str | None = "0039_accounting_periods"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- payment currency / rate snapshot ---------------------------------
    op.add_column("payments", sa.Column("currency", sa.String(3), nullable=True))
    op.add_column("payments", sa.Column("exchange_rate", sa.Numeric(18, 6), nullable=True))
    op.create_index("ix_payments_created_at", "payments", ["created_at"])

    # Backfill from the linked document: debt rows carry their own
    # currency/rate; sale payments inherit the sale document currency.
    op.execute(
        """
        UPDATE payments p
        SET currency = data.currency,
            exchange_rate = data.exchange_rate
        FROM (
            SELECT p2.id,
                   COALESCE(cd.currency, sd.currency, s.currency) AS currency,
                   COALESCE(cd.exchange_rate, sd.exchange_rate, s.exchange_rate) AS exchange_rate
            FROM payments p2
            LEFT JOIN customer_debts cd ON cd.id = p2.customer_debt_id
            LEFT JOIN supplier_debts sd ON sd.id = p2.supplier_debt_id
            LEFT JOIN sales s ON s.id = p2.sale_id
        ) AS data
        WHERE p.id = data.id
          AND data.currency IS NOT NULL
        """
    )

    # --- idempotency keys ---------------------------------------------------
    op.add_column("sales", sa.Column("idempotency_key", sa.String(64), nullable=True))
    op.create_unique_constraint("uq_sales_idempotency_key", "sales", ["idempotency_key"])
    op.add_column("stock_transactions", sa.Column("idempotency_key", sa.String(64), nullable=True))
    op.create_unique_constraint(
        "uq_stock_transactions_idempotency_key", "stock_transactions", ["idempotency_key"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_stock_transactions_idempotency_key", "stock_transactions", type_="unique")
    op.drop_column("stock_transactions", "idempotency_key")
    op.drop_constraint("uq_sales_idempotency_key", "sales", type_="unique")
    op.drop_column("sales", "idempotency_key")
    op.drop_index("ix_payments_created_at", table_name="payments")
    op.drop_column("payments", "exchange_rate")
    op.drop_column("payments", "currency")

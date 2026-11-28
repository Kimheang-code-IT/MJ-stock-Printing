"""Financial integrity CHECK constraints (docs/05 §financial invariants).

Every constraint was checked against the live data BEFORE this migration —
zero incompatible rows (2026-11 audit). The rules deliberately ALLOW the
payment-reversal model: a reversal row may be negative when it points at an
original payment; every ordinary payment must be non-negative.

    payments               ordinary rows >= 0; reversal rows keep their sign
    payments.exchange_rate NULL or > 0 (KHR per 1 USD)
    customer_debts         original/paid/remaining >= 0
    supplier_debts         original/paid/remaining >= 0
    sales                  grand_total/paid/debt >= 0
    sale_returns           refund_amount >= 0
    purchase_returns       refund_amount >= 0
    expenses               amount >= 0
    stock_transactions     tax_amount >= 0
    stock_batches          remaining quantity >= 0 (VOID batches stay at 0)

Deliberately NOT constrained: `stock_transaction_items.quantity` (adjustment
lines store a signed delta) and `stock_batch_allocations.quantity` (signed by
design). No data is rewritten — if any row violated a rule the migration
would fail loudly instead of silently changing history.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0043_financial_check_constraints"
down_revision: str | None = "0042_inventory_batches"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_payments_amount_sign",
        "payments",
        "(reversal_of_id IS NOT NULL) OR (amount >= 0)",
    )
    op.create_check_constraint(
        "ck_payments_exchange_rate_positive",
        "payments",
        "exchange_rate IS NULL OR exchange_rate > 0",
    )
    op.create_check_constraint(
        "ck_customer_debts_amounts_nonnegative",
        "customer_debts",
        "original_amount >= 0 AND paid_amount >= 0 AND remaining_amount >= 0",
    )
    op.create_check_constraint(
        "ck_supplier_debts_amounts_nonnegative",
        "supplier_debts",
        "original_amount >= 0 AND paid_amount >= 0 AND remaining_amount >= 0",
    )
    op.create_check_constraint(
        "ck_sales_amounts_nonnegative",
        "sales",
        "grand_total >= 0 AND paid_amount >= 0 AND debt_amount >= 0",
    )
    op.create_check_constraint(
        "ck_sale_returns_refund_nonnegative",
        "sale_returns",
        "refund_amount >= 0",
    )
    op.create_check_constraint(
        "ck_purchase_returns_refund_nonnegative",
        "purchase_returns",
        "refund_amount >= 0",
    )
    op.create_check_constraint(
        "ck_expenses_amount_nonnegative",
        "expenses",
        "amount >= 0",
    )
    op.create_check_constraint(
        "ck_stock_transactions_tax_nonnegative",
        "stock_transactions",
        "tax_amount >= 0",
    )
    op.create_check_constraint(
        "ck_stock_batches_quantity_nonnegative",
        "stock_batches",
        "quantity >= 0",
    )


def downgrade() -> None:
    op.drop_constraint("ck_stock_batches_quantity_nonnegative", "stock_batches", type_="check")
    op.drop_constraint("ck_stock_transactions_tax_nonnegative", "stock_transactions", type_="check")
    op.drop_constraint("ck_expenses_amount_nonnegative", "expenses", type_="check")
    op.drop_constraint("ck_purchase_returns_refund_nonnegative", "purchase_returns", type_="check")
    op.drop_constraint("ck_sale_returns_refund_nonnegative", "sale_returns", type_="check")
    op.drop_constraint("ck_sales_amounts_nonnegative", "sales", type_="check")
    op.drop_constraint("ck_supplier_debts_amounts_nonnegative", "supplier_debts", type_="check")
    op.drop_constraint("ck_customer_debts_amounts_nonnegative", "customer_debts", type_="check")
    op.drop_constraint("ck_payments_exchange_rate_positive", "payments", type_="check")
    op.drop_constraint("ck_payments_amount_sign", "payments", type_="check")

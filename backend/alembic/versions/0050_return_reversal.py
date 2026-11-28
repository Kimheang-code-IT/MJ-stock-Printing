"""Return reversal (Reverse Back) — business decision 2026-11.

A recorded sale return or purchase return can be reversed by privileged
users: the returned quantities go back on the documents, the stock effects
are compensated, the refund/credit payment gets ONE compensating negative
entry and the debt balances are restored. The return row itself is preserved
and marked with who/when/why.

Downgrade drops the three reversal columns from both tables.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0050_return_reversal"
down_revision: str | None = "0049_sale_item_uom"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _reversal_columns(table: str) -> None:
    op.add_column(table, sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(table, sa.Column("reversed_by", sa.Uuid(), nullable=True))
    op.add_column(table, sa.Column("reversal_reason", sa.Text(), nullable=True))


def _drop_reversal_columns(table: str) -> None:
    op.drop_column(table, "reversal_reason")
    op.drop_column(table, "reversed_by")
    op.drop_column(table, "reversed_at")


def upgrade() -> None:
    _reversal_columns("sale_returns")
    _reversal_columns("purchase_returns")


def downgrade() -> None:
    _drop_reversal_columns("purchase_returns")
    _drop_reversal_columns("sale_returns")

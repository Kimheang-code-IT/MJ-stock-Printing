"""Snapshot the sale UOM on invoice lines (business decision 2026-11).

A POS line sold in a non-base UOM keeps its selected unit on the invoice:
`uom_code` (display unit) and `uom_factor` (base units per 1 selected unit) —
quantity stays stored in the product's base UOM, so the printed line shows
`quantity ÷ factor` in the selected unit and `unit_price × factor` per unit.

Downgrade drops both columns.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0049_sale_item_uom"
down_revision: str | None = "0048_sale_service_lines"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("sale_items", sa.Column("uom_code", sa.String(20), nullable=True))
    op.add_column("sale_items", sa.Column("uom_factor", sa.Numeric(18, 6), nullable=True))


def downgrade() -> None:
    op.drop_column("sale_items", "uom_factor")
    op.drop_column("sale_items", "uom_code")

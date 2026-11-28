"""Unit of Measure system: master data + product UOM setup + per-UOM pricing.

Revision ID: 0037_uoms
Revises: 0036_google_sheets_backup
Create Date: 2026-09-25

Re-introduces a richer Unit of Measure system (categories, base unit per
category, conversion factor and decimal precision) plus the product-side
configuration:

- units_of_measure    — UOM master data. ``base_uom_id IS NULL`` marks the
  base unit of its category; ``conversion_factor`` converts one unit into the
  category base (1 cm² = 0.0001 m²).
- product_uom_prices  — optional alternative UOMs per product with their own
  conversion factor to the product base UOM and a sale price.
- products.base_uom_id / purchase_uom_id / sale_uom_id — product UOM setup.

Historical transactions keep their stored base-unit quantities; nothing is
recalculated here.
"""

import uuid
from decimal import Decimal

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0037_uoms"
down_revision = "0036_google_sheets_backup"
branch_labels = None
depends_on = None

# Base unit per category (base_uom_id = NULL, factor = 1).
BASE_UOMS = (
    # code, name, category, symbol, precision
    ("PCS", "Piece", "QUANTITY", "pcs", 0),
    ("KG", "Kilogram", "WEIGHT", "kg", 3),
    ("M", "Meter", "LENGTH", "m", 3),
    ("M2", "Square Meter", "AREA", "m²", 4),
    ("L", "Liter", "VOLUME", "L", 3),
)

# Derived units: (code, name, category, base_code, factor, symbol, precision)
DERIVED_UOMS = (
    ("BOX", "Box", "QUANTITY", "PCS", Decimal("1"), "box", 0),
    ("PACK", "Pack", "QUANTITY", "PCS", Decimal("1"), "pack", 0),
    ("CASE", "Case", "QUANTITY", "PCS", Decimal("1"), "case", 0),
    ("G", "Gram", "WEIGHT", "KG", Decimal("0.001"), "g", 3),
    ("TON", "Tonne", "WEIGHT", "KG", Decimal("1000"), "t", 3),
    ("MM", "Millimeter", "LENGTH", "M", Decimal("0.001"), "mm", 3),
    ("CM", "Centimeter", "LENGTH", "M", Decimal("0.01"), "cm", 3),
    ("INCH", "Inch", "LENGTH", "M", Decimal("0.0254"), "in", 4),
    ("FT", "Foot", "LENGTH", "M", Decimal("0.3048"), "ft", 4),
    ("MM2", "Square Millimeter", "AREA", "M2", Decimal("0.000001"), "mm²", 6),
    ("CM2", "Square Centimeter", "AREA", "M2", Decimal("0.0001"), "cm²", 4),
    ("IN2", "Square Inch", "AREA", "M2", Decimal("0.00064516"), "in²", 6),
    ("FT2", "Square Foot", "AREA", "M2", Decimal("0.09290304"), "ft²", 6),
    ("ML", "Milliliter", "VOLUME", "L", Decimal("0.001"), "ml", 3),
    ("M3", "Cubic Meter", "VOLUME", "L", Decimal("1000"), "m³", 3),
)


def _uom_table():
    return sa.table(
        "units_of_measure",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("code", sa.String),
        sa.column("name", sa.String),
        sa.column("symbol", sa.String),
        sa.column("category", sa.String),
        sa.column("base_uom_id", postgresql.UUID(as_uuid=True)),
        sa.column("conversion_factor", sa.Numeric),
        sa.column("decimal_precision", sa.Integer),
        sa.column("status", sa.String),
    )


def upgrade() -> None:
    op.create_table(
        "units_of_measure",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("code", sa.String(50), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("symbol", sa.String(20), nullable=True),
        sa.Column("category", sa.String(20), nullable=False),
        sa.Column(
            "base_uom_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("units_of_measure.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("conversion_factor", sa.Numeric(30, 12), nullable=False, server_default="1"),
        sa.Column("decimal_precision", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="ACTIVE"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("code", name="uq_units_of_measure_code"),
        sa.CheckConstraint("conversion_factor > 0", name="ck_units_of_measure_factor_positive"),
        sa.CheckConstraint("decimal_precision >= 0 AND decimal_precision <= 8", name="ck_uom_precision"),
    )
    op.create_index("ix_units_of_measure_category", "units_of_measure", ["category"])
    op.create_index("ix_units_of_measure_base_uom_id", "units_of_measure", ["base_uom_id"])

    table = _uom_table()
    base_ids: dict[str, uuid.UUID] = {code: uuid.uuid4() for code, *_ in BASE_UOMS}
    op.bulk_insert(
        table,
        [
            {
                "id": base_ids[code],
                "code": code,
                "name": name,
                "symbol": symbol,
                "category": category,
                "base_uom_id": None,
                "conversion_factor": Decimal("1"),
                "decimal_precision": precision,
                "status": "ACTIVE",
            }
            for code, name, category, symbol, precision in BASE_UOMS
        ]
        + [
            {
                "id": uuid.uuid4(),
                "code": code,
                "name": name,
                "symbol": symbol,
                "category": category,
                "base_uom_id": base_ids[base_code],
                "conversion_factor": factor,
                "decimal_precision": precision,
                "status": "ACTIVE",
            }
            for code, name, category, base_code, factor, symbol, precision in DERIVED_UOMS
        ],
    )

    # Per-product alternative UOMs with conversion + sale price.
    op.create_table(
        "product_uom_prices",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "product_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("products.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "uom_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("units_of_measure.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("factor_to_base", sa.Numeric(30, 12), nullable=False, server_default="1"),
        sa.Column("sale_price", sa.Numeric(18, 2), nullable=False, server_default="0.00"),
        sa.Column("is_default_sale", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("product_id", "uom_id", name="uq_product_uom_prices_product_uom"),
        sa.CheckConstraint("factor_to_base > 0", name="ck_product_uom_prices_factor_positive"),
    )
    op.create_index("ix_product_uom_prices_product_id", "product_uom_prices", ["product_id"])

    # Product UOM setup: base (backfilled to PCS) + optional purchase/sale UOMs.
    op.add_column("products", sa.Column("base_uom_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("products", sa.Column("purchase_uom_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("products", sa.Column("sale_uom_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.execute(
        sa.text(
            "UPDATE products SET base_uom_id = :pcs WHERE base_uom_id IS NULL"
        ).bindparams(pcs=base_ids["PCS"])
    )
    for column in ("base_uom_id", "purchase_uom_id", "sale_uom_id"):
        op.create_foreign_key(
            f"fk_products_{column}",
            "products",
            "units_of_measure",
            [column],
            ["id"],
            ondelete="RESTRICT",
        )
        op.create_index(f"ix_products_{column}", "products", [column])


def downgrade() -> None:
    for column in ("sale_uom_id", "purchase_uom_id", "base_uom_id"):
        op.drop_index(f"ix_products_{column}", table_name="products")
        op.drop_constraint(f"fk_products_{column}", "products", type_="foreignkey")
        op.drop_column("products", column)
    op.drop_index("ix_product_uom_prices_product_id", table_name="product_uom_prices")
    op.drop_table("product_uom_prices")
    op.drop_index("ix_units_of_measure_base_uom_id", table_name="units_of_measure")
    op.drop_index("ix_units_of_measure_category", table_name="units_of_measure")
    op.drop_table("units_of_measure")

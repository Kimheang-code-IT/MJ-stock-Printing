"""Setup master-data models (brands, categories, customers, suppliers, UOMs).

The five setup entities (plus their per-party debt tables which the POS /
purchase flows create) live in ONE module so all simple master-data CRUD is
implemented in a single place and stays reusable by inventory, purchasing,
sales and POS.

Database notes:
- table names, columns and IDs are unchanged — existing data, foreign keys
  and relationships keep working (no data migration);
- the legacy ``status`` column of the five setup tables stays in the database
  for compatibility, but is no longer part of any API schema: setup records
  have no Active/Inactive lifecycle, they exist or they do not.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.modules.stock.models import Product

# Ordered UOM category vocabulary (kept in sync with the frontend UOM module).
UOM_CATEGORIES: tuple[str, ...] = ("QUANTITY", "WEIGHT", "LENGTH", "AREA", "VOLUME")


class Brand(Base):
    __tablename__ = "brands"
    __table_args__ = (UniqueConstraint("code", name="uq_brands_code"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    logo_object_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # legacy column (see module docstring) — never exposed through the API
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class Category(Base):
    __tablename__ = "categories"
    # Unnamed so PostgreSQL uses its implicit constraint name (the migration
    # creates it unnamed too); keeps model <-> migration drift-free.
    __table_args__ = (UniqueConstraint("code"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # legacy column (see module docstring) — never exposed through the API
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class Customer(Base):
    __tablename__ = "customers"
    __table_args__ = (
        Index("ix_customers_name", "name"),
        Index("ix_customers_phone", "phone"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_walk_in: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # legacy column (see module docstring) — never exposed through the API
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class CustomerDebt(Base):
    """Created from POS debt sales; payments are immutable transactions."""

    __tablename__ = "customer_debts"
    __table_args__ = (
        Index("ix_customer_debts_customer_id", "customer_id"),
        Index("ix_customer_debts_status", "status"),
        CheckConstraint(
            "original_amount >= 0 AND paid_amount >= 0 AND remaining_amount >= 0",
            name="ck_customer_debts_amounts_nonnegative",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False
    )
    sale_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sales.id", ondelete="RESTRICT"), nullable=False
    )
    invoice_no: Mapped[str] = mapped_column(String(50), nullable=False)
    original_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    paid_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=Decimal("0.00"))
    remaining_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Document currency: every amount on this document is in THIS currency
    # (never mixed). exchange_rate = KHR per 1 USD (1 for USD documents).
    currency: Mapped[str] = mapped_column(String(10), nullable=False, default="USD", server_default="USD")
    exchange_rate: Mapped[Decimal] = mapped_column(
        Numeric(18, 6), nullable=False, default=Decimal("1"), server_default="1"
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="UNPAID")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class Supplier(Base):
    __tablename__ = "suppliers"
    __table_args__ = (Index("ix_suppliers_name", "name"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    company_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    contact_person: Mapped[str | None] = mapped_column(String(200), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # legacy column (see module docstring) — never exposed through the API
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class SupplierDebt(Base):
    """Created from confirmed Stock In transactions when not fully paid."""

    __tablename__ = "supplier_debts"
    __table_args__ = (
        Index("ix_supplier_debts_supplier_id", "supplier_id"),
        Index("ix_supplier_debts_status", "status"),
        CheckConstraint(
            "original_amount >= 0 AND paid_amount >= 0 AND remaining_amount >= 0",
            name="ck_supplier_debts_amounts_nonnegative",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=False
    )
    stock_transaction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("stock_transactions.id", ondelete="RESTRICT"), nullable=False
    )
    document_no: Mapped[str] = mapped_column(String(50), nullable=False)
    original_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    paid_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=Decimal("0.00"))
    remaining_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Document currency: every amount on this document is in THIS currency
    # (never mixed). exchange_rate = KHR per 1 USD (1 for USD documents).
    currency: Mapped[str] = mapped_column(String(10), nullable=False, default="USD", server_default="USD")
    exchange_rate: Mapped[Decimal] = mapped_column(
        Numeric(18, 6), nullable=False, default=Decimal("1"), server_default="1"
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="UNPAID")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class UnitOfMeasure(Base):
    """Unit of Measure master data + per-product UOM pricing.

    Spec section 2.1.3 (units of measure). Every UOM belongs to exactly one
    category (QUANTITY / WEIGHT / LENGTH / AREA / VOLUME) and carries a
    conversion factor to that category's base unit:

        base_quantity = entered_quantity x conversion_factor

    The base unit of a category has a NULL ``base_uom_id`` and a factor of 1.
    Conversions are only ever allowed between UOMs of the same category.
    """

    __tablename__ = "units_of_measure"
    __table_args__ = (
        UniqueConstraint("code", name="uq_units_of_measure_code"),
        CheckConstraint("conversion_factor > 0", name="ck_units_of_measure_factor_positive"),
        CheckConstraint("decimal_precision >= 0 AND decimal_precision <= 8", name="ck_uom_precision"),
        Index("ix_units_of_measure_category", "category"),
        Index("ix_units_of_measure_base_uom_id", "base_uom_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    # Optional display symbol (m², cm², kg.) kept separate from the ASCII code.
    symbol: Mapped[str | None] = mapped_column(String(20), nullable=True)
    category: Mapped[str] = mapped_column(String(20), nullable=False)
    # NULL identifies the category's base unit.
    base_uom_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("units_of_measure.id", ondelete="RESTRICT"), nullable=True
    )
    conversion_factor: Mapped[Decimal] = mapped_column(
        Numeric(30, 12), nullable=False, default=Decimal("1"), server_default="1"
    )
    decimal_precision: Mapped[int] = mapped_column(Integer, nullable=False, default=2, server_default="2")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # legacy column (see module docstring) — never exposed through the API
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE", server_default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    base_uom_ref: Mapped["UnitOfMeasure | None"] = relationship(
        "UnitOfMeasure", remote_side=[id], lazy="selectin"
    )


class ProductUomPrice(Base):
    """A product's optional alternative UOM with its own conversion + price.

    ``factor_to_base`` converts one unit of ``uom_id`` into the product's base
    UOM (e.g. product base = Bottle: 1 Pack -> 6, 1 Case -> 24). ``sale_price``
    is the price for one ``uom_id`` unit; ``is_default_sale`` marks the UOM the
    POS preselects.
    """

    __tablename__ = "product_uom_prices"
    __table_args__ = (
        UniqueConstraint("product_id", "uom_id", name="uq_product_uom_prices_product_uom"),
        CheckConstraint("factor_to_base > 0", name="ck_product_uom_prices_factor_positive"),
        Index("ix_product_uom_prices_product_id", "product_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False
    )
    uom_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("units_of_measure.id", ondelete="RESTRICT"), nullable=False
    )
    factor_to_base: Mapped[Decimal] = mapped_column(
        Numeric(30, 12), nullable=False, default=Decimal("1"), server_default="1"
    )
    sale_price: Mapped[Decimal] = mapped_column(
        Numeric(18, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    is_default_sale: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    product_ref: Mapped["Product"] = relationship("Product", back_populates="uom_prices")
    uom_ref: Mapped[UnitOfMeasure] = relationship("UnitOfMeasure", lazy="selectin")


def convert_quantity(
    quantity: Decimal,
    *,
    from_factor: Decimal,
    from_category: str,
    to_factor: Decimal,
    to_category: str,
) -> Decimal:
    """Convert ``quantity`` from one UOM to another of the same category.

    ``from_factor`` / ``to_factor`` are the factors to their shared category
    base, so the result is ``quantity * from_factor / to_factor``. Raises
    ``ValueError`` on a cross-category (incompatible) conversion.
    """

    if from_category != to_category:
        raise ValueError(
            f"Cannot convert between incompatible UOM categories: {from_category} -> {to_category}"
        )
    if to_factor == 0:
        raise ValueError("Conversion target factor must not be zero")
    return (Decimal(quantity) * Decimal(from_factor)) / Decimal(to_factor)

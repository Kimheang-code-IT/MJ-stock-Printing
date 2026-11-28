from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator

PAYMENT_METHODS = {"CASH", "BANK_QR", "CUSTOMER_DEBT"}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------- search


class POSProductOut(BaseModel):
    id: UUID
    sku: str | None
    name: str
    category_id: UUID | None
    category_name: str | None = None
    selling_price: Decimal
    quantity: Decimal = Decimal("0")
    image_object_key: str | None
    image_url: str | None = None
    status: str


# --------------------------------------------------------------------- sale


class SaleItemRequest(BaseModel):
    """One POS cart line (snake_case and camelCase accepted).

    A line is either a PRODUCT line (`product_id`, unit_price defaults to the
    product's selling price) or a manual SERVICE line (`description` + amount,
    no product, no stock movement).
    """

    model_config = ConfigDict(populate_by_name=True)

    product_id: UUID | None = Field(
        default=None, validation_alias=AliasChoices("product_id", "productId")
    )
    # Manual SERVICE line: free-text description shown on the invoice.
    description: str | None = Field(default=None, max_length=200)
    quantity: Decimal = Field(default=Decimal("1"), gt=0)
    # Zero is a valid price (free / promotional line); only negatives are rejected.
    unit_price: Decimal | None = Field(
        default=None,
        ge=0,
        validation_alias=AliasChoices("unit_price", "unitPrice"),
    )
    # Sold-by-area lines: when both are given, the billed quantity is
    # height × width × quantity (per-piece m² × piece count).
    height: Decimal | None = Field(default=None, gt=0)
    width: Decimal | None = Field(default=None, gt=0)
    # Selected sale UOM snapshot (invoice display): uom_factor = base units
    # per 1 selected unit. Quantity sent stays in the product's base unit.
    uom_code: str | None = Field(default=None, max_length=20, validation_alias=AliasChoices("uom_code", "uomCode"))
    uom_factor: Decimal | None = Field(
        default=None, gt=0, validation_alias=AliasChoices("uom_factor", "uomFactor")
    )

    @model_validator(mode="after")
    def validate_line(self):
        if self.product_id is None:
            self.description = (self.description or "").strip()
            if not self.description:
                raise ValueError("Service lines require a description")
            if self.unit_price is None:
                raise ValueError("Service lines require an amount")
            if self.height is not None or self.width is not None:
                raise ValueError("Service lines cannot have dimensions")
            if self.uom_code is not None or self.uom_factor is not None:
                raise ValueError("Service lines cannot have a UOM")
        else:
            # PRODUCT line: description is the optional TEMPORARY invoice extra
            # text; whitespace-only means no extra text.
            if self.description is not None:
                self.description = self.description.strip() or None
        return self


class SaleCreateRequest(BaseModel):
    """PosCompleteSaleInput — camelCase keys from the frontend, snake_case
    accepted too.

    `amount_received` / paidAmount is payment for THIS sale only (grand_total =
    subtotal + delivery). `deposit` is the separate budget applied
    to selected prior customer debts via included_debt_ids and never inflates
    the current sale total.

    Cash→CASH and Bank→BANK_QR describe the tender, not whether the sale
    is settled. Zero paid is allowed; the service requires a registered
    customer for any outstanding balance. CUSTOMER_DEBT remains accepted
    for existing API clients."""

    model_config = ConfigDict(populate_by_name=True)

    customer_id: UUID | None = Field(
        default=None,
        validation_alias=AliasChoices("customer_id", "customerId"),
    )
    sale_date: datetime | None = None
    payment_method: str = Field(
        default="CASH",
        validation_alias=AliasChoices("payment_method", "paymentMethod"),
    )
    amount_received: Decimal = Field(
        default=Decimal("0"),
        ge=0,
        validation_alias=AliasChoices("amount_received", "paidAmount", "paid_amount"),
    )
    delivery_price: Decimal = Field(
        default=Decimal("0"),
        ge=0,
        validation_alias=AliasChoices("delivery_price", "deliveryPrice"),
    )
    # Open customer-debt rows settled in this transaction from `deposit`
    # (separate from amount_received / current-sale payment).
    included_debt_ids: list[UUID] = Field(
        default_factory=list,
        validation_alias=AliasChoices("included_debt_ids", "includedDebtIds"),
    )
    # Budget for settling included prior debts (not part of sale grand_total).
    deposit: Decimal = Field(default=Decimal("0"), ge=0)
    deposit_method: str | None = Field(default=None, pattern="^(CASH|BANK_QR)$")
    reference_no: str | None = Field(default=None, max_length=100)
    note: str | None = None
    due_date: date | None = Field(
        default=None,
        validation_alias=AliasChoices("due_date", "dueDate"),
    )
    # Document currency: every amount on this sale (lines, delivery,
    # paid, debt) is in THIS currency. exchange_rate = KHR per 1 USD.
    currency: str = Field(default="USD", pattern="^(USD|KHR)$")
    exchange_rate: Decimal = Field(
        default=Decimal("1"),
        gt=0,
        validation_alias=AliasChoices("exchange_rate", "exchangeRate"),
    )
    # Client-generated retry key: repeating the same checkout request with
    # the same key returns the original invoice instead of a duplicate.
    idempotency_key: str | None = Field(
        default=None,
        max_length=64,
        validation_alias=AliasChoices("idempotency_key", "idempotencyKey"),
    )
    # One payment in the DOCUMENT currency (split / mixed-currency checkout
    # removed 2026-11 by business decision).
    items: list[SaleItemRequest] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_request(self):
        if self.payment_method not in PAYMENT_METHODS:
            raise ValueError("payment_method must be CASH, BANK_QR or CUSTOMER_DEBT")
        if self.payment_method == "CUSTOMER_DEBT" and self.deposit_method is None:
            self.deposit_method = "CASH"
        return self


class SaleUpdateRequest(BaseModel):
    """PATCH /pos/sales/{id} — edit a completed sale (no returns).

    Items/quantities/prices/delivery are re-applied; the original
    stock is reversed before the new lines are
    applied. The customer and any recorded payments stay untouched — the
    outstanding customer debt is recalculated from the new grand total.
    """

    model_config = ConfigDict(populate_by_name=True)

    sale_date: datetime | None = None
    delivery_price: Decimal = Field(
        default=Decimal("0"),
        ge=0,
        validation_alias=AliasChoices("delivery_price", "deliveryPrice"),
    )
    note: str | None = None
    currency: str = Field(default="USD", pattern="^(USD|KHR)$")
    exchange_rate: Decimal = Field(
        default=Decimal("1"),
        gt=0,
        validation_alias=AliasChoices("exchange_rate", "exchangeRate"),
    )
    items: list[SaleItemRequest] = Field(min_length=1)


class SaleItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    # NULL marks a manual SERVICE line (description kept in product_name).
    product_id: UUID | None
    product_name: str
    sku: str | None
    height: Decimal | None = None
    width: Decimal | None = None
    area_m2: Decimal | None = None
    quantity: Decimal
    unit_price: Decimal
    unit_cost: Decimal
    line_total: Decimal
    returned_quantity: Decimal
    # Selected sale UOM snapshot (invoice display; NULL on base-unit lines).
    uom_code: str | None = None
    uom_factor: Decimal | None = None


class SaleOut(BaseModel):
    id: UUID
    invoice_no: str
    customer_id: UUID
    customer_name: str | None = None
    sale_date: datetime
    subtotal: Decimal
    delivery_price: Decimal = Decimal("0")
    deliveryPrice: Decimal = Decimal("0")
    grand_total: Decimal
    paid_amount: Decimal
    debt_amount: Decimal
    payment_status: str
    sale_status: str
    cashier_id: UUID
    note: str | None
    change_amount: Decimal = Decimal("0")
    currency: str = "USD"
    exchange_rate: Decimal = Decimal("1")
    items: list[SaleItemOut]


class PaymentReversalRequest(BaseModel):
    """POST /pos/payments/{id}/reverse — correct an erroneous payment.

    The original row is preserved; a compensating negative entry is posted."""

    model_config = ConfigDict(populate_by_name=True)

    reason: str = Field(min_length=1, max_length=1000)


class PaymentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    payment_no: str
    payment_type: str
    payment_method: str
    amount: Decimal
    currency: str | None = None
    exchange_rate: Decimal | None = None
    document_currency: str | None = None
    tendered_currency: str | None = None
    tendered_amount: Decimal | None = None
    reversal_of_id: UUID | None = None
    reversed_at: datetime | None = None
    reversal_reason: str | None = None
    reference_no: str | None
    customer_debt_id: UUID | None = None
    supplier_debt_id: UUID | None = None
    note: str | None = None
    created_at: datetime


# ------------------------------------------------------------------- return


class SaleReturnItemRequest(BaseModel):
    """One return line; camelCase keys accepted (UI adapter contract)."""

    model_config = ConfigDict(populate_by_name=True)

    sale_item_id: UUID = Field(validation_alias=AliasChoices("sale_item_id", "saleItemId"))
    quantity: Decimal = Field(gt=0)
    restock: bool = True


class SaleReturnRequest(BaseModel):
    """POST /pos/sales/{id}/return body. `items` is canonical; `lines` is an
    accepted alias so both API dialects work (spec 2.1.7)."""

    reason: str = Field(min_length=1, max_length=1000)
    items: list[SaleReturnItemRequest] = Field(
        min_length=1, validation_alias=AliasChoices("items", "lines")
    )
    return_date: datetime | None = None
    # Tender used when the refund exceeds the open customer debt (cash out).
    refund_method: str = Field(default="CASH", validation_alias=AliasChoices("refund_method", "refundMethod"))


class SaleReturnItemOut(BaseModel):
    id: UUID
    sale_item_id: UUID
    product_id: UUID | None
    product_name: str | None = None
    quantity: Decimal
    refund_amount: Decimal
    restock: bool


class SaleReturnOut(BaseModel):
    id: UUID
    return_no: str
    sale_id: UUID
    invoice_no: str | None = None
    return_date: datetime
    refund_amount: Decimal
    reason: str
    items: list[SaleReturnItemOut]


# -------------------------------------------------------------------- debts


class DebtPaymentRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    amount: Decimal = Field(gt=0)
    payment_method: str = Field(pattern="^(CASH|BANK_QR)$")
    reference_no: str | None = Field(default=None, max_length=100)
    note: str | None = None
    # Cross-currency tender (1 USD = X KHR): amount stays in the debt's
    # document currency; these record the money actually handed over.
    payment_currency: str | None = Field(
        default=None,
        pattern="^(USD|KHR)$",
        validation_alias=AliasChoices("payment_currency", "paymentCurrency"),
    )
    exchange_rate: Decimal | None = Field(
        default=None,
        gt=0,
        validation_alias=AliasChoices("exchange_rate", "exchangeRate"),
    )
    tendered_amount: Decimal | None = Field(
        default=None,
        ge=0,
        validation_alias=AliasChoices("tendered_amount", "tenderedAmount"),
    )


class CustomerDebtOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    customer_id: UUID
    sale_id: UUID
    invoice_no: str
    original_amount: Decimal
    paid_amount: Decimal
    remaining_amount: Decimal
    due_date: date | None
    status: str
    currency: str = "USD"
    exchange_rate: Decimal = Decimal("1")
    created_at: datetime

"""Shared read-only party transaction history (customers / suppliers).

One normalized ledger per party, sourced ONLY from the existing confirmed
transaction tables (sales, stock transactions, sale/purchase returns and the
immutable payments table) — no new history storage.

Normalization rules (one response schema for every type):

- Sale / Purchase: ``total_amount`` = document total, ``payment_amount`` =
  paid amount, ``remaining_amount`` = the document's historical outstanding
  debt (NULL when the document carries no debt — never fabricated).
- Returns: immutable refund documents — ``total_amount`` = refund amount;
  no payment/balance columns are invented (NULL).
- Payments: ``total_amount`` = NULL, ``payment_amount`` = paid amount, and a
  remaining balance only when the payment references a still-open debt row.
  A payment connected to both a document and a debt is emitted exactly once
  (every branch selects from ``Payment`` once — no join fan-out).
- Currency is the historical document currency (USD/KHR); a payment inherits
  it from the linked sale / debt / stock transaction and stays NULL when no
  link determines it. Values are never re-converted.
- Branches: drafts are excluded (``StockTransaction.status != 'DRAFT'``);
  reversed / cancelled documents are INCLUDED with their true status.
- One query: the branches are UNION ALL-ed and paginated server-side with
  ``transaction_date DESC, id DESC`` (stable tie-breaker) — no loading of all
  rows into memory and no N+1 (purchase totals aggregate in SQL).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date as date_cls
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import (
    Column,
    Numeric,
    func,
    literal,
    select,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ValidationError
from app.modules.pos.models import Payment, Sale, SaleReturn
from app.modules.setups.models import CustomerDebt, SupplierDebt
from app.modules.stock.models import PurchaseReturn, StockTransaction, StockTransactionItem

PartyKind = Literal["customer", "supplier"]

# Typed NULLs keep UNION column types stable across branches.
_NULL_NUM = Numeric(18, 2)


def _null_num():
    return literal(None, _NULL_NUM)


class PartyTransactionRow(BaseModel):
    """One normalized party transaction row (spec §5 response contract)."""

    model_config = ConfigDict()

    id: uuid.UUID
    transaction_date: datetime
    document_no: str
    transaction_type: str
    description: str | None = None
    total_amount: Decimal | None = None
    payment_amount: Decimal | None = None
    remaining_amount: Decimal | None = None
    currency: str | None = None
    status: str | None = None
    document_id: uuid.UUID
    document_type: str
    document_ref: uuid.UUID | None = None


CUSTOMER_PAYMENT_TYPES = ("SALE_PAYMENT", "CUSTOMER_DEBT_PAYMENT")
SUPPLIER_PAYMENT_TYPES = ("STOCK_IN_PAYMENT", "SUPPLIER_DEBT_PAYMENT", "SUPPLIER_RETURN_CREDIT")

CUSTOMER_TRANSACTION_TYPES = ("SALE", "SALE_RETURN", *CUSTOMER_PAYMENT_TYPES)
SUPPLIER_TRANSACTION_TYPES = ("PURCHASE", "PURCHASE_RETURN", *SUPPLIER_PAYMENT_TYPES)

ALLOWED_TYPES = {
    "customer": CUSTOMER_TRANSACTION_TYPES,
    "supplier": SUPPLIER_TRANSACTION_TYPES,
}

SORTABLE_COLUMNS = {
    "transaction_date",
    "document_no",
    "total_amount",
    "payment_amount",
    "remaining_amount",
}


def _customer_transaction_branches(party_id: uuid.UUID) -> list:
    """One select per customer transaction kind with a common projection."""

    sale_branch = (
        select(
            Sale.sale_date.label("transaction_date"),
            Sale.invoice_no.label("document_no"),
            literal("SALE").label("transaction_type"),
            Sale.note.label("description"),
            Sale.grand_total.label("total_amount"),
            Sale.paid_amount.label("payment_amount"),
            Sale.debt_amount.label("remaining_amount"),
            Sale.currency.label("currency"),
            Sale.payment_status.label("status"),
            Sale.id.label("document_id"),
            literal("SALE").label("document_type"),
            Sale.id.label("document_ref"),
            Sale.id.label("id"),
        )
        .where(Sale.customer_id == party_id)
    )

    return_branch = (
        select(
            SaleReturn.return_date.label("transaction_date"),
            SaleReturn.return_no.label("document_no"),
            literal("SALE_RETURN").label("transaction_type"),
            SaleReturn.reason.label("description"),
            SaleReturn.refund_amount.label("total_amount"),
            _null_num().label("payment_amount"),
            _null_num().label("remaining_amount"),
            Sale.currency.label("currency"),
            Sale.sale_status.label("status"),
            SaleReturn.id.label("document_id"),
            literal("SALE_RETURN").label("document_type"),
            SaleReturn.sale_id.label("document_ref"),
            SaleReturn.id.label("id"),
        )
        .join(Sale, Sale.id == SaleReturn.sale_id)
        .where(Sale.customer_id == party_id)
    )

    # Sale / debt payments: the party filter is on Payment.customer_id, so each
    # payment row appears once even when it references both a sale and a debt
    # (outer joins are 1:1 by primary key — no fan-out, no duplication).
    payments_branch = (
        select(
            Payment.created_at.label("transaction_date"),
            Payment.payment_no.label("document_no"),
            Payment.payment_type.label("transaction_type"),
            Payment.note.label("description"),
            _null_num().label("total_amount"),
            Payment.amount.label("payment_amount"),
            CustomerDebt.remaining_amount.label("remaining_amount"),
            func.coalesce(Sale.currency, CustomerDebt.currency).label("currency"),
            literal("COMPLETED").label("status"),
            Payment.id.label("document_id"),
            literal("PAYMENT").label("document_type"),
            func.coalesce(Sale.id, CustomerDebt.sale_id).label("document_ref"),
            Payment.id.label("id"),
        )
        .outerjoin(Sale, Sale.id == Payment.sale_id)
        .outerjoin(CustomerDebt, CustomerDebt.id == Payment.customer_debt_id)
        .where(
            Payment.customer_id == party_id,
            Payment.payment_type.in_(CUSTOMER_PAYMENT_TYPES),
        )
    )
    return [sale_branch, return_branch, payments_branch]


def _supplier_transaction_branches(party_id: uuid.UUID) -> list:
    """Purchase (Stock In), purchase return and supplier payment branches for
    one supplier. Purchase totals aggregate in the SQL (no N+1 rows); paid /
    remaining come from the supplier debt when one exists and default to the
    document total (settled at once) otherwise."""

    items_agg = (
        select(
            StockTransactionItem.stock_transaction_id.label("transaction_id"),
            func.coalesce(func.sum(StockTransactionItem.line_total), 0).label("items_total"),
        )
        .group_by(StockTransactionItem.stock_transaction_id)
        .subquery()
    )
    purchase_branch = (
        select(
            StockTransaction.transaction_date.label("transaction_date"),
            StockTransaction.document_no.label("document_no"),
            literal("PURCHASE").label("transaction_type"),
            StockTransaction.note.label("description"),
            (items_agg.c.items_total + StockTransaction.tax_amount).label("total_amount"),
            func.coalesce(
                SupplierDebt.paid_amount,
                items_agg.c.items_total + StockTransaction.tax_amount,
            ).label("payment_amount"),
            SupplierDebt.remaining_amount.label("remaining_amount"),
            StockTransaction.currency.label("currency"),
            StockTransaction.status.label("status"),
            StockTransaction.id.label("document_id"),
            literal("PURCHASE").label("document_type"),
            StockTransaction.id.label("document_ref"),
            StockTransaction.id.label("id"),
        )
        .join(items_agg, items_agg.c.transaction_id == StockTransaction.id, isouter=True)
        .outerjoin(SupplierDebt, SupplierDebt.stock_transaction_id == StockTransaction.id)
        .where(
            StockTransaction.supplier_id == party_id,
            StockTransaction.transaction_type == "STOCK_IN",
            StockTransaction.status != "DRAFT",  # drafts are not financial history
        )
    )

    return_branch = (
        select(
            PurchaseReturn.return_date.label("transaction_date"),
            PurchaseReturn.return_no.label("document_no"),
            literal("PURCHASE_RETURN").label("transaction_type"),
            PurchaseReturn.reason.label("description"),
            PurchaseReturn.refund_amount.label("total_amount"),
            _null_num().label("payment_amount"),
            _null_num().label("remaining_amount"),
            StockTransaction.currency.label("currency"),
            literal("COMPLETED").label("status"),
            PurchaseReturn.id.label("document_id"),
            literal("PURCHASE_RETURN").label("document_type"),
            PurchaseReturn.stock_transaction_id.label("document_ref"),
            PurchaseReturn.id.label("id"),
        )
        .join(StockTransaction, StockTransaction.id == PurchaseReturn.stock_transaction_id)
        .where(StockTransaction.supplier_id == party_id)
    )

    referenced_purchase_currency = (
        select(StockTransaction.currency)
        .where(
            StockTransaction.document_no == Payment.reference_no,
            StockTransaction.supplier_id == Payment.supplier_id,
        )
        .limit(1)
        .correlate(Payment)
        .scalar_subquery()
    )
    referenced_purchase_id = (
        select(StockTransaction.id)
        .where(
            StockTransaction.document_no == Payment.reference_no,
            StockTransaction.supplier_id == Payment.supplier_id,
        )
        .limit(1)
        .correlate(Payment)
        .scalar_subquery()
    )
    referenced_return_purchase = (
        select(PurchaseReturn.stock_transaction_id)
        .where(PurchaseReturn.return_no == Payment.reference_no)
        .limit(1)
        .correlate(Payment)
        .scalar_subquery()
    )
    payments_branch = (
        select(
            Payment.created_at.label("transaction_date"),
            Payment.payment_no.label("document_no"),
            Payment.payment_type.label("transaction_type"),
            Payment.note.label("description"),
            _null_num().label("total_amount"),
            Payment.amount.label("payment_amount"),
            SupplierDebt.remaining_amount.label("remaining_amount"),
            func.coalesce(
                SupplierDebt.currency,
                referenced_purchase_currency,
            ).label("currency"),
            literal("COMPLETED").label("status"),
            Payment.id.label("document_id"),
            literal("PAYMENT").label("document_type"),
            func.coalesce(
                SupplierDebt.stock_transaction_id,
                referenced_purchase_id,
                referenced_return_purchase,
            ).label("document_ref"),
            Payment.id.label("id"),
        )
        .outerjoin(SupplierDebt, SupplierDebt.id == Payment.supplier_debt_id)
        .where(
            Payment.supplier_id == party_id,
            Payment.payment_type.in_(SUPPLIER_PAYMENT_TYPES),
        )
    )
    return [purchase_branch, return_branch, payments_branch]


def _build_union_stmt(kind: PartyKind, party_id: uuid.UUID):
    """Party-filtered UNION ALL of every branch (one row per transaction)."""

    branches = (
        _customer_transaction_branches(party_id)
        if kind == "customer"
        else _supplier_transaction_branches(party_id)
    )
    return union_all(*branches).subquery()


def _where_conditions(
    u,
    *,
    q: str | None,
    requested_type: str | None,
    date_from: date_cls | None,
    date_to: date_cls | None,
    currency: str | None,
    status: str | None,
) -> list:
    conditions: list = []
    if q and q.strip():
        conditions.append(u.c.document_no.ilike(f"%{q.strip()}%"))
    if requested_type:
        conditions.append(u.c.transaction_type == requested_type)
    if date_from:
        conditions.append(u.c.transaction_date >= datetime(date_from.year, date_from.month, date_from.day, tzinfo=timezone.utc))
    if date_to:
        end = datetime(date_to.year, date_to.month, date_to.day, tzinfo=timezone.utc) + timedelta(
            days=1
        )
        conditions.append(u.c.transaction_date < end)
    if currency:
        conditions.append(func.upper(u.c.currency) == currency.strip().upper())
    if status:
        conditions.append(func.upper(u.c.status) == status.strip().upper())
    return conditions


@dataclass(frozen=True)
class TransactionsResult:
    items: list[PartyTransactionRow]
    total: int


async def party_transactions(
    session: AsyncSession,
    kind: PartyKind,
    party_id: uuid.UUID,
    *,
    page: int = 1,
    page_size: int = 20,
    q: str | None = None,
    transaction_type: str | None = None,
    date_from: date_cls | None = None,
    date_to: date_cls | None = None,
    currency: str | None = None,
    status: str | None = None,
    sort_by: str | None = None,
    sort_order: str | None = None,
) -> TransactionsResult:
    """Normalized, paginated transaction history for ONE party.

    The caller (router) has already 404-ed an unknown party, so this function
    only filters the confirmed transaction tables by the exact party id.
    """

    requested_type = (transaction_type or "").strip().upper() or None
    if requested_type and requested_type not in ALLOWED_TYPES[kind]:
        raise ValidationError(f"Unsupported transaction type '{transaction_type}' for this party")

    u = _build_union_stmt(kind, party_id)
    conditions = _where_conditions(
        u,
        q=q,
        requested_type=requested_type,
        date_from=date_from,
        date_to=date_to,
        currency=currency,
        status=status,
    )
    selected = select(u)
    for condition in conditions:
        selected = selected.where(condition)

    order_direction = (sort_order or "desc").strip().lower()
    if order_direction not in ("asc", "desc"):
        raise ValidationError("sort_order must be 'asc' or 'desc'")
    if sort_by and sort_by not in SORTABLE_COLUMNS:
        raise ValidationError(f"Unsupported sort field '{sort_by}'")
    if sort_by:
        col: Column = getattr(u.c, sort_by)
        # Transaction date keeps its stable id tie-breaker either way.
        primary = col.asc() if order_direction == "asc" else col.desc()
        selected = selected.order_by(primary, u.c.id.desc())
    else:
        selected = selected.order_by(u.c.transaction_date.desc(), u.c.id.desc())

    count_stmt = select(func.count()).select_from(u)
    for condition in conditions:
        count_stmt = count_stmt.where(condition)
    total = (await session.execute(count_stmt)).scalar_one()

    safe_page_size = max(1, min(int(page_size or 20), 100))
    safe_page = max(1, page or 1)
    offset = (safe_page - 1) * safe_page_size
    rows = await session.execute(selected.offset(offset).limit(safe_page_size))

    items = [PartyTransactionRow.model_validate(dict(row._mapping)) for row in rows.all()]
    return TransactionsResult(items=items, total=int(total))

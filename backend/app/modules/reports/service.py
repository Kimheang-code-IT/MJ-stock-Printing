"""Report aggregation service — spec section 2.1.10 (five approved reports).

All reports are read-only aggregations over the authoritative transaction
tables; every metric must reconcile with the underlying movements/payments.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import DateTime, String, case, cast, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.exceptions import ValidationError
from app.modules.auth.models import User
from app.modules.setups.models import Customer, CustomerDebt
from app.modules.pos.models import Payment, Sale, SaleItem, SaleReturn, SaleReturnItem
from app.modules.pos.settlement import sale_settlement_expressions
from app.modules.reports.models import Expense
from app.modules.reports.schemas import ExpenseCreate
from app.modules.stock.models import (
    Product,
    PurchaseReturn,
    PurchaseReturnItem,
    StockMovement,
    StockTransaction,
    StockTransactionItem,
)
from app.modules.setups.models import Supplier, SupplierDebt
from app.shared.audit.service import record_audit

from app.shared.pagination.params import parse_date_range

Q2 = Decimal("0.01")
Q4 = Decimal("0.0001")

# CSV exports are bounded so a single request cannot materialize an unbounded
# row set into memory (P4); the body is also streamed in chunks.
EXPORT_ROW_LIMIT = 20000


def _usd(expression, currency_col, rate_col):
    """Normalize a money expression recorded in a document currency to USD
    (KHR rows divide by the exchange rate applied on the document; USD rows
    pass through). Multi-currency aggregates must never mix raw amounts."""
    return case((currency_col == "KHR", expression / rate_col), else_=expression)


def _day_start(value: date) -> datetime:
    return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)


def _range(start: date | str | None, end: date | str | None) -> tuple[datetime, datetime]:
    """Half-open [start, end) UTC window; list params may pass raw strings."""
    if isinstance(start, str):
        parsed, _ = parse_date_range(start, None)
        start = parsed.date() if parsed else None
    if isinstance(end, str):
        _, parsed = parse_date_range(None, end)
        end = parsed.date() if parsed else None
    today = datetime.now(timezone.utc).date()
    end_date = end or today
    start_date = start or (end_date - timedelta(days=29))
    if start_date > end_date:
        start_date, end_date = end_date, start_date
    return _day_start(start_date), _day_start(end_date + timedelta(days=1))


class ReportsService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ---------------------------------------------------------- sales report

    def _sales_query(self) -> select:
        paid, remaining, status, method = sale_settlement_expressions()
        # Latest customer-debt due date for the sale (one debt row per sale).
        due_date = (
            select(CustomerDebt.due_date)
            .where(CustomerDebt.sale_id == Sale.id)
            .order_by(CustomerDebt.created_at.desc(), CustomerDebt.id)
            .limit(1)
            .correlate(Sale)
            .scalar_subquery()
        )
        return (
            select(
                Sale.id,
                Sale.sale_date,
                Sale.invoice_no,
                Customer.name.label("customer_name"),
                # Line snapshot (not the live product master): manual SERVICE
                # lines have no product and carry the typed description.
                SaleItem.id.label("sale_item_id"),
                SaleItem.product_id.label("product_id"),
                SaleItem.product_name.label("product_name"),
                SaleItem.sku,
                SaleItem.quantity,
                SaleItem.unit_price,
                SaleItem.line_total,
                SaleItem.returned_quantity,
                SaleItem.unit_cost,
                SaleItem.height,
                SaleItem.width,
                SaleItem.area_m2,
                SaleItem.uom_code,
                SaleItem.uom_factor,
                User.full_name.label("cashier_name"),
                remaining.label("debt_amount"),
                method.label("current_payment_method"),
                # Document currency of the sale — reprints and grouped report
                # rows must use the stored rate, never the shop's current one.
                Sale.currency,
                Sale.exchange_rate,
                # Original totals and current settlement repeat per item;
                # later AR payments must not remain at checkout-only values.
                Sale.subtotal.label("subtotal"),
                Sale.delivery_price.label("delivery_price"),
                Sale.grand_total.label("grand_total"),
                paid.label("paid_amount"),
                status.label("payment_status"),
                Sale.note.label("note"),
                due_date.label("due_date"),
            )
            .select_from(SaleItem)
            .join(Sale, Sale.id == SaleItem.sale_id)
            .join(Customer, Customer.id == Sale.customer_id)
            .join(User, User.id == Sale.cashier_id)
            .outerjoin(Product, Product.id == SaleItem.product_id)
        )

    @staticmethod
    def _sales_row(row, payment_method: str) -> dict:
        quantity = Decimal(row.quantity)
        returned = Decimal(row.returned_quantity)
        line_total = Decimal(row.line_total)
        unit_cost = Decimal(row.unit_cost)
        net_quantity = quantity - returned
        return_amount = (line_total * returned / quantity).quantize(Q2) if quantity else Q2 * 0
        net_sales = line_total - return_amount
        # unit_cost is per unit in the canonical USD cost currency; convert to
        # the document (sale) currency so the report line matches the invoice.
        cost_usd = unit_cost * net_quantity
        cost = (
            (cost_usd * Decimal(row.exchange_rate or 1)).quantize(Q2)
            if str(row.currency or "USD").upper() == "KHR"
            else cost_usd.quantize(Q2)
        )
        return {
            "sale_id": row.id,
            "sale_item_id": row.sale_item_id,
            "product_id": row.product_id,
            "sale_date": row.sale_date,
            "invoice_no": row.invoice_no,
            "customer_name": row.customer_name,
            "product_name": row.product_name,
            "sku": row.sku,
            "quantity": quantity,
            "returned_quantity": returned,
            "returnable_quantity": (quantity - returned).quantize(Q4),
            # Sold-by-area sale line dimensions (NULL for count-based lines).
            "height": row.height,
            "width": row.width,
            "area_m2": row.area_m2,
            # Selected sale UOM snapshot (invoice display; NULL = base unit).
            "uom_code": row.uom_code,
            "uom_factor": row.uom_factor,
            "selling_price": Decimal(row.unit_price),
            "sales_amount": line_total,
            "return_amount": return_amount,
            "net_quantity": net_quantity,
            "cost": cost,
            "gross_profit": (net_sales - cost).quantize(Q2),
            "debt_amount": Decimal(row.debt_amount or 0),
            "cashier_name": row.cashier_name,
            "payment_method": payment_method,
            # Original totals/current settlement — grouped rows take these once.
            "subtotal": Decimal(row.subtotal or 0),
            "delivery_price": Decimal(row.delivery_price or 0),
            "grand_total": Decimal(row.grand_total or 0),
            "paid_amount": Decimal(row.paid_amount or 0),
            "payment_status": row.payment_status,
            "note": row.note,
            "due_date": row.due_date,
            # Document currency snapshot for grouped rows / invoice reprints.
            "currency": row.currency,
            "exchange_rate": row.exchange_rate,
        }

    async def _payment_methods(self, sale_ids: list) -> dict:
        if not sale_ids:
            return {}
        result = await self.session.execute(
            select(Payment.sale_id, Payment.payment_method).where(
                Payment.sale_id.in_(sale_ids), Payment.payment_type == "SALE_PAYMENT"
            )
        )
        return {sale_id: method for sale_id, method in result.all()}

    async def sales_report(
        self,
        *,
        q: str | None,
        customer_id,
        product_id,
        category_id,
        cashier_id,
        payment_method: str | None,
        start: date | None,
        end: date | None,
        page: int,
        limit: int,
    ) -> tuple[list[dict], int]:
        start_at, end_at = _range(start, end)

        def apply_filters(target):
            _, remaining, _, current_method = sale_settlement_expressions()
            target = target.where(Sale.sale_date >= start_at, Sale.sale_date < end_at)
            if q:
                target = target.where(Sale.invoice_no.ilike(f"%{q.strip()}%"))
            if customer_id is not None:
                target = target.where(Sale.customer_id == customer_id)
            if product_id is not None:
                target = target.where(SaleItem.product_id == product_id)
            if category_id is not None:
                target = target.where(Product.category_id == category_id)
            if cashier_id is not None:
                target = target.where(Sale.cashier_id == cashier_id)
            if payment_method == "CUSTOMER_DEBT":
                target = target.where(remaining > 0)
            elif payment_method in ("CASH", "BANK_QR"):
                # Fully tendered sales only: exclude debt sales whose deposit
                # was also paid in this method.
                target = target.where(remaining == 0, current_method == payment_method)
            return target

        stmt = apply_filters(self._sales_query())
        count_stmt = apply_filters(
            select(func.count())
            .select_from(SaleItem)
            .join(Sale, Sale.id == SaleItem.sale_id)
            .outerjoin(Product, Product.id == SaleItem.product_id)
        )
        total = (await self.session.execute(count_stmt)).scalar_one()

        rows = list(
            (
                await self.session.execute(
                    stmt.order_by(Sale.sale_date.desc(), SaleItem.id)
                    .offset((page - 1) * limit)
                    .limit(limit)
                )
            ).all()
        )
        methods = await self._payment_methods([row.id for row in rows])

        data = []
        for row in rows:
            # Debt sales (any remaining credit) are reported as CUSTOMER_DEBT,
            # tendered sales carry their payment method, unpaid debt shows UNPAID.
            if Decimal(row.debt_amount) > 0:
                method = "CUSTOMER_DEBT"
            else:
                method = row.current_payment_method or methods.get(row.id, "UNPAID")
            data.append(self._sales_row(row, method))
        return data, int(total)

    async def sales_report_export(self, **filters) -> list[dict]:
        filters["page"] = 1
        filters["limit"] = EXPORT_ROW_LIMIT
        rows, _ = await self.sales_report(**filters)
        return rows

    # ------------------------------------------------------- purchase report

    def _purchase_query(self) -> select:
        # Tender recorded for the stock-in (the earliest payment on the
        # purchase document) — shown as the Purchase Report Payment Method.
        payment_method = (
            select(Payment.payment_method)
            .where(Payment.reference_no == StockTransaction.document_no)
            .where(Payment.payment_type.in_(("STOCK_IN_PAYMENT", "SUPPLIER_DEBT_PAYMENT")))
            .order_by(Payment.created_at)
            .limit(1)
            .correlate(StockTransaction)
            .scalar_subquery()
            .label("payment_method")
        )
        return (
            select(
                StockTransaction.id,
                StockTransaction.document_no,
                StockTransaction.transaction_date,
                StockTransaction.supplier_id,
                Supplier.name.label("supplier_name"),
                # Service rows carry no product — the line description stands in.
                func.coalesce(Product.name, StockTransactionItem.description).label("product_name"),
                Product.sku,
                StockTransactionItem.id.label("stock_transaction_item_id"),
                StockTransactionItem.product_id.label("product_id"),
                StockTransactionItem.quantity,
                StockTransactionItem.returned_quantity,
                StockTransactionItem.unit_cost,
                StockTransactionItem.line_total,
                StockTransactionItem.height,
                StockTransactionItem.width,
                StockTransactionItem.area_m2,
                StockTransaction.status.label("document_status"),
                StockTransaction.cancel_reason,
                StockTransaction.draft_paid_amount,
                StockTransaction.draft_payment_method,
                StockTransaction.currency,
                StockTransaction.exchange_rate,
                StockTransaction.note,
                StockTransaction.tax_amount,
                payment_method,
            )
            .select_from(StockTransactionItem)
            .join(StockTransaction, StockTransaction.id == StockTransactionItem.stock_transaction_id)
            .join(Product, Product.id == StockTransactionItem.product_id, isouter=True)
            .join(Supplier, Supplier.id == StockTransaction.supplier_id, isouter=True)
            .where(StockTransaction.transaction_type == "STOCK_IN")
        )

    async def purchase_report(
        self,
        *,
        q: str | None,
        supplier_id,
        product_id,
        status: str | None,
        start: date | None,
        end: date | None,
        page: int,
        limit: int,
        transaction_id: uuid.UUID | None = None,
    ) -> tuple[list[dict], int]:
        start_at, end_at = _range(start, end)

        def apply_filters(target):
            if transaction_id is not None:
                # Exact document navigation must also resolve older purchases.
                target = target.where(StockTransaction.id == transaction_id)
            else:
                target = target.where(
                    StockTransaction.transaction_date >= start_at,
                    StockTransaction.transaction_date < end_at,
                )
            if q:
                target = target.where(StockTransaction.document_no.ilike(f"%{q.strip()}%"))
            if supplier_id is not None:
                target = target.where(StockTransaction.supplier_id == supplier_id)
            if product_id is not None:
                target = target.where(StockTransactionItem.product_id == product_id)
            if status:
                target = target.where(StockTransaction.status == status)
            return target

        stmt = apply_filters(self._purchase_query())
        count_stmt = apply_filters(
            select(func.count())
            .select_from(StockTransactionItem)
            .join(StockTransaction, StockTransaction.id == StockTransactionItem.stock_transaction_id)
        )
        total = (await self.session.execute(count_stmt)).scalar_one()

        rows = await self.session.execute(
            stmt.order_by(StockTransaction.transaction_date.desc(), StockTransactionItem.id)
            .offset((page - 1) * limit)
            .limit(limit)
        )
        raw = rows.all()

        transaction_ids = list({row.id for row in raw})
        debts: dict = {}
        if transaction_ids:
            debt_rows = await self.session.execute(
                select(SupplierDebt).where(SupplierDebt.stock_transaction_id.in_(transaction_ids))
            )
            debts = {debt.stock_transaction_id: debt for debt in debt_rows.scalars().all()}

        data = []
        for row in raw:
            debt = debts.get(row.id)
            remaining = Decimal(debt.remaining_amount) if debt else Decimal("0.00")
            quantity = Decimal(row.quantity)
            returned = Decimal(row.returned_quantity)
            unit_cost = Decimal(row.unit_cost)
            data.append(
                {
                    "transaction_id": row.id,
                    "stock_transaction_item_id": row.stock_transaction_item_id,
                    "product_id": row.product_id,
                    "document_no": row.document_no,
                    "transaction_date": row.transaction_date,
                    "supplier_name": row.supplier_name,
                    "supplier_id": row.supplier_id,
                    "product_name": row.product_name,
                    "sku": row.sku,
                    "quantity": quantity,
                    "returned_quantity": returned,
                    "returnable_quantity": (quantity - returned).quantize(Q4),
                    "return_amount": (returned * unit_cost).quantize(Q2),
                    "height": row.height,
                    "width": row.width,
                    "area_m2": row.area_m2,
                    "cost_price": unit_cost,
                    "total_cost": Decimal(row.line_total),
                    # Draft lifecycle (docs/04): a DRAFT/CANCELLED purchase has
                    # no stock, no payment and no AP — never paid on paper.
                    "paid_amount": (
                        Decimal("0.00")
                        if row.document_status in ("DRAFT", "CANCELLED")
                        else (Decimal(row.line_total) - remaining if debt else Decimal(row.line_total))
                    ),
                    "remaining_debt": (
                        Decimal("0.00")
                        if row.document_status in ("DRAFT", "CANCELLED")
                        else remaining
                    ),
                    "status": (
                        row.document_status
                        if row.document_status in ("DRAFT", "CANCELLED")
                        else (debt.status if debt else "PAID")
                    ),
                    "document_status": row.document_status,
                    "cancel_reason": row.cancel_reason,
                    # Draft intent (docs/04 §draft UI): the planned payment is
                    # shown separately; nothing is posted until confirmation.
                    "draft_paid_amount": (
                        row.draft_paid_amount
                        if row.document_status == "DRAFT"
                        else None
                    ),
                    "draft_payment_method": (
                        row.draft_payment_method
                        if row.document_status == "DRAFT"
                        else None
                    ),
                    "currency": row.currency,
                    "exchange_rate": row.exchange_rate,
                    # Header fields the purchase Edit form reloads (repeated
                    # per line; the SPA groups rows client-side).
                    "note": row.note,
                    "tax_amount": Decimal(row.tax_amount or 0),
                    "payment_method": row.payment_method,
                }
            )
        return data, int(total)

    # ---------------------------------------------------------- debt reports

    async def customer_debt_report(
        self,
        *,
        q: str | None,
        customer_id,
        status: str | None,
        currency: str | None = None,
        user_id=None,
        start: date | None,
        end: date | None,
        page: int,
        limit: int,
    ) -> tuple[list[dict], int]:
        """Invoice-level customer debt rows (spec 2.1.10 Customer Debt Report).

        The Date column/filter is the invoice (sale) date; every UNPAID,
        PARTIAL and PAID debt document is one row. `currency` is an optional
        document-currency filter — USD and KHR rows are never mixed.
        `user_id` narrows to the cashier who created the source sale.
        """
        start_at, end_at = _range(start, end)

        def apply_filters(target):
            target = target.where(Sale.sale_date >= start_at, Sale.sale_date < end_at)
            if q:
                pattern = f"%{q.strip()}%"
                target = target.where(
                    CustomerDebt.invoice_no.ilike(pattern)
                    | Customer.name.ilike(pattern)
                    | Customer.code.ilike(pattern)
                )
            if customer_id is not None:
                target = target.where(CustomerDebt.customer_id == customer_id)
            if status:
                target = target.where(CustomerDebt.status == status)
            if currency:
                target = target.where(CustomerDebt.currency == currency)
            if user_id is not None:
                target = target.where(Sale.cashier_id == user_id)
            return target

        base = (
            select(CustomerDebt, Customer.name, Customer.code, Sale.sale_date, Sale.cashier_id, User.full_name)
            .join(Customer, Customer.id == CustomerDebt.customer_id)
            .join(Sale, Sale.id == CustomerDebt.sale_id)
            .outerjoin(User, User.id == Sale.cashier_id)
        )
        count_base = (
            select(func.count())
            .select_from(CustomerDebt)
            .join(Customer, Customer.id == CustomerDebt.customer_id)
            .join(Sale, Sale.id == CustomerDebt.sale_id)
        )
        total = (await self.session.execute(apply_filters(count_base))).scalar_one()
        rows = await self.session.execute(
            apply_filters(base)
            .order_by(Sale.sale_date.desc(), CustomerDebt.created_at.desc(), CustomerDebt.id)
            .offset((page - 1) * limit)
            .limit(limit)
        )
        data = [
            {
                "debt_id": debt.id,
                "sale_id": debt.sale_id,
                "customer_id": debt.customer_id,
                "customer_name": name,
                "customer_code": code,
                "date": sale_date,
                "invoice_no": debt.invoice_no,
                "invoice_total": debt.original_amount,
                "paid_amount": debt.paid_amount,
                "remaining_amount": debt.remaining_amount,
                "due_date": debt.due_date,
                "status": debt.status,
                "currency": debt.currency,
                "exchange_rate": debt.exchange_rate,
                "user_id": cashier_id,
                "user_name": user_name,
                "created_at": debt.created_at,
            }
            for debt, name, code, sale_date, cashier_id, user_name in rows.all()
        ]
        return data, int(total)

    async def supplier_debt_report(
        self,
        *,
        q: str | None,
        supplier_id,
        status: str | None,
        currency: str | None = None,
        user_id=None,
        start: date | None,
        end: date | None,
        page: int,
        limit: int,
    ) -> tuple[list[dict], int]:
        """Document-level supplier debt rows (spec 2.1.10 Supplier Debt Report).

        The Date column/filter is the stock-in / purchase date; every UNPAID,
        PARTIAL and PAID debt document is one row. `currency` is an optional
        document-currency filter — USD and KHR rows are never mixed.
        `user_id` narrows to the user who created the source Stock In.
        """
        start_at, end_at = _range(start, end)

        def apply_filters(target):
            target = target.where(
                StockTransaction.transaction_date >= start_at,
                StockTransaction.transaction_date < end_at,
            )
            if q:
                pattern = f"%{q.strip()}%"
                target = target.where(
                    SupplierDebt.document_no.ilike(pattern)
                    | Supplier.name.ilike(pattern)
                    | Supplier.code.ilike(pattern)
                )
            if supplier_id is not None:
                target = target.where(SupplierDebt.supplier_id == supplier_id)
            if status:
                target = target.where(SupplierDebt.status == status)
            if currency:
                target = target.where(SupplierDebt.currency == currency)
            if user_id is not None:
                target = target.where(StockTransaction.created_by == user_id)
            return target

        base = (
            select(
                SupplierDebt,
                Supplier.name,
                Supplier.code,
                StockTransaction.transaction_date,
                StockTransaction.created_by,
                User.full_name,
            )
            .join(Supplier, Supplier.id == SupplierDebt.supplier_id)
            .join(StockTransaction, StockTransaction.id == SupplierDebt.stock_transaction_id)
            .outerjoin(User, User.id == StockTransaction.created_by)
        )
        count_base = (
            select(func.count())
            .select_from(SupplierDebt)
            .join(Supplier, Supplier.id == SupplierDebt.supplier_id)
            .join(StockTransaction, StockTransaction.id == SupplierDebt.stock_transaction_id)
        )
        total = (await self.session.execute(apply_filters(count_base))).scalar_one()
        rows = await self.session.execute(
            apply_filters(base)
            .order_by(
                StockTransaction.transaction_date.desc(),
                SupplierDebt.created_at.desc(),
                SupplierDebt.id,
            )
            .offset((page - 1) * limit)
            .limit(limit)
        )
        data = [
            {
                "debt_id": debt.id,
                "supplier_id": debt.supplier_id,
                "supplier_name": name,
                "supplier_code": code,
                "date": transaction_date,
                "document_no": debt.document_no,
                "total_amount": debt.original_amount,
                "paid_amount": debt.paid_amount,
                "remaining_amount": debt.remaining_amount,
                "due_date": debt.due_date,
                "status": debt.status,
                "currency": debt.currency,
                "exchange_rate": debt.exchange_rate,
                "user_id": created_by,
                "user_name": user_name,
                "created_at": debt.created_at,
            }
            for debt, name, code, transaction_date, created_by, user_name in rows.all()
        ]
        return data, int(total)

    # --------------------------------------------------------- finance report

    async def finance_report(self, *, start: date | None, end: date | None) -> dict:
        start_at, end_at = _range(start, end)
        if start is None and end is None:
            # No period selected (frontend date picker cleared): report
            # everything instead of _range's last-30-days fallback.
            start_at = _day_start(date(2000, 1, 1))
            end_at = _day_start(datetime.now(timezone.utc).date() + timedelta(days=1))
        period_start = start_at.date()
        period_end = end_at.date() - timedelta(days=1)

        sales_total = await self.session.execute(
            select(func.coalesce(func.sum(_usd(Sale.grand_total, Sale.currency, Sale.exchange_rate)), 0)).where(
                Sale.sale_date >= start_at, Sale.sale_date < end_at
            )
        )
        refunds = await self.session.execute(
            select(func.coalesce(func.sum(_usd(SaleReturn.refund_amount, Sale.currency, Sale.exchange_rate)), 0))
            .select_from(SaleReturn)
            .join(Sale, Sale.id == SaleReturn.sale_id)
            .where(
                SaleReturn.return_date >= start_at, SaleReturn.return_date < end_at,
                # Reversed-back returns never happened financially.
                SaleReturn.reversed_at.is_(None),
            )
        )
        purchase_total = await self.session.execute(
            select(func.coalesce(func.sum(_usd(StockTransactionItem.line_total, StockTransaction.currency, StockTransaction.exchange_rate)), 0))
            .select_from(StockTransactionItem)
            .join(StockTransaction, StockTransaction.id == StockTransactionItem.stock_transaction_id)
            .where(
                StockTransaction.transaction_type == "STOCK_IN",
                StockTransaction.transaction_date >= start_at,
                StockTransaction.transaction_date < end_at,
            )
        )
        customer_debt = await self.session.execute(
            select(func.coalesce(func.sum(_usd(CustomerDebt.remaining_amount, CustomerDebt.currency, CustomerDebt.exchange_rate)), 0))
        )
        supplier_debt = await self.session.execute(
            select(func.coalesce(func.sum(_usd(SupplierDebt.remaining_amount, SupplierDebt.currency, SupplierDebt.exchange_rate)), 0))
        )
        operating_expense = await self.session.execute(
            select(func.coalesce(func.sum(_usd(Expense.amount, Expense.currency, Expense.exchange_rate)), 0)).where(
                Expense.expense_date >= start_at.date(),
                Expense.expense_date < end_at.date(),
            )
        )
        # Cash actually paid to suppliers in the period: the payment made when a
        # purchase is received (full or partial) plus every later debt
        # repayment. Each payment row is a single cash-out, so a purchase and
        # its repayments are never counted twice.
        supplier_payment_rows = self._finance_supplier_payment_stmt().subquery()
        supplier_payment = await self.session.execute(
            select(
                func.coalesce(
                    func.sum(
                        _usd(
                            supplier_payment_rows.c.amount,
                            supplier_payment_rows.c.currency,
                            supplier_payment_rows.c.exchange_rate,
                        )
                    ),
                    0,
                )
            ).where(
                supplier_payment_rows.c.entry_date >= start_at,
                supplier_payment_rows.c.entry_date < end_at,
            )
        )

        # Damage/expiry losses come from the movement cost ledger, which is
        # recorded per movement (base-unit cost at mutation time) and has no
        # document currency — those sums stay as recorded.
        async def loss(movement_type: str) -> Decimal:
            result = await self.session.execute(
                select(
                    func.coalesce(func.sum(-StockMovement.quantity_delta * StockMovement.unit_cost), 0)
                ).where(
                    StockMovement.movement_type == movement_type,
                    StockMovement.quantity_delta < 0,
                    StockMovement.created_at >= start_at,
                    StockMovement.created_at < end_at,
                )
            )
            return Decimal(result.scalar_one())

        damage_loss = await loss("DAMAGE")

        sold = await self.session.execute(
            select(func.coalesce(func.sum(SaleItem.unit_cost * SaleItem.quantity), 0))
            .select_from(SaleItem)
            .join(Sale, Sale.id == SaleItem.sale_id)
            .where(Sale.sale_date >= start_at, Sale.sale_date < end_at)
        )
        restocked = await self.session.execute(
            select(func.coalesce(func.sum(SaleReturnItem.quantity * SaleItem.unit_cost), 0))
            .select_from(SaleReturnItem)
            .join(SaleItem, SaleItem.id == SaleReturnItem.sale_item_id)
            .join(SaleReturn, SaleReturn.id == SaleReturnItem.sale_return_id)
            .join(Sale, Sale.id == SaleItem.sale_id)
            .where(
                SaleReturnItem.restock.is_(True),
                SaleReturn.return_date >= start_at,
                SaleReturn.return_date < end_at,
                # Reversed-back returns never happened (stock was taken out again).
                SaleReturn.reversed_at.is_(None),
            )
        )

        total_sales = Decimal(sales_total.scalar_one()) - Decimal(refunds.scalar_one())
        cogs = Decimal(sold.scalar_one()) - Decimal(restocked.scalar_one())
        gross_profit = total_sales - cogs
        operating_expenses = Decimal(operating_expense.scalar_one())
        supplier_payments = Decimal(supplier_payment.scalar_one())
        # Total Expense = operating expenses + cash paid to suppliers; Net
        # Result includes operating expenses and supplier payments (spec 2.1.10).
        total_expense = operating_expenses + supplier_payments
        net_result = gross_profit - damage_loss - total_expense

        return {
            "period_start": period_start,
            "period_end": period_end,
            "total_sales": total_sales,
            "total_expense": total_expense,
            "total_purchase_cost": Decimal(purchase_total.scalar_one()),
            "total_customer_debt": Decimal(customer_debt.scalar_one()),
            "total_supplier_debt": Decimal(supplier_debt.scalar_one()),
            "cost_of_goods_sold": cogs,
            "stock_damage_loss": damage_loss,
            "gross_profit": gross_profit,
            "operating_expenses": operating_expenses,
            "supplier_payments": supplier_payments,
            "net_result": net_result,
        }

    # ------------------------------------------------- finance entries (table)

    def _finance_income_stmt(self) -> select:
        """Income rows = customer cash actually received (never manually added).

        Cash-basis: the tender taken at checkout (`SALE_PAYMENT`) plus every
        later customer-debt collection (`CUSTOMER_DEBT_PAYMENT`). A credit sale
        only becomes income when the customer pays, so unpaid debt never
        inflates income and collections always show as their own row."""
        sale = aliased(Sale)
        debt = aliased(CustomerDebt)
        debt_sale = aliased(Sale)
        return (
            select(
                Payment.id.label("id"),
                Payment.created_at.label("entry_date"),
                literal("income", type_=String).label("entry_type"),
                func.coalesce(
                    sale.invoice_no,
                    Payment.reference_no,
                    debt_sale.invoice_no,
                    Payment.payment_no,
                ).label("reference"),
                case(
                    (Payment.payment_type == "SALE_PAYMENT", literal("Sales")),
                    else_=literal("Customer Payment"),
                ).label("category"),
                func.coalesce(Customer.name, literal("")).label("description"),
                Payment.amount.label("amount"),
                # Payment has no currency of its own: inherit the sale's
                # document currency (directly, or via the debt it settles).
                func.coalesce(sale.currency, debt_sale.currency, literal("USD")).label("currency"),
                func.coalesce(sale.exchange_rate, debt_sale.exchange_rate, literal(1)).label("exchange_rate"),
                Payment.payment_method.label("payment_method"),
                func.coalesce(User.full_name, literal("")).label("created_by_name"),
                Payment.created_at.label("created_at"),
            )
            .select_from(Payment)
            .outerjoin(sale, sale.id == Payment.sale_id)
            .outerjoin(Customer, Customer.id == Payment.customer_id)
            .outerjoin(User, User.id == Payment.created_by)
            .outerjoin(debt, debt.id == Payment.customer_debt_id)
            .outerjoin(debt_sale, debt_sale.id == debt.sale_id)
            .where(Payment.payment_type.in_(("SALE_PAYMENT", "CUSTOMER_DEBT_PAYMENT")))
        )

    def _finance_expense_stmt(self) -> select:
        """Expense rows from user-recorded operating expenses."""
        return (
            select(
                Expense.id.label("id"),
                cast(Expense.expense_date, DateTime(timezone=True)).label("entry_date"),
                literal("expense", type_=String).label("entry_type"),
                func.coalesce(Expense.reference, Expense.category).label("reference"),
                Expense.category.label("category"),
                Expense.description.label("description"),
                Expense.amount.label("amount"),
                Expense.currency.label("currency"),
                Expense.exchange_rate.label("exchange_rate"),
                func.coalesce(Expense.payment_method, literal("")).label("payment_method"),
                func.coalesce(User.full_name, literal("")).label("created_by_name"),
                Expense.created_at.label("created_at"),
            )
            .select_from(Expense)
            .join(User, User.id == Expense.created_by)
        )

    def _finance_supplier_payment_stmt(self) -> select:
        """Expense rows for cash paid to suppliers.

        Every purchase creates one immutable `Payment` for the amount paid at
        receipt (`STOCK_IN_PAYMENT` when settled in full, `SUPPLIER_DEBT_PAYMENT`
        when part is left on credit) and each later repayment adds another
        `SUPPLIER_DEBT_PAYMENT`. Summing these rows gives the true supplier
        cash-out without counting a purchase and its repayment twice.
        """
        purchase = aliased(StockTransaction)
        return (
            select(
                Payment.id.label("id"),
                Payment.created_at.label("entry_date"),
                literal("expense", type_=String).label("entry_type"),
                func.coalesce(Payment.reference_no, Payment.payment_no).label("reference"),
                case(
                    (Payment.payment_type == "STOCK_IN_PAYMENT", literal("Purchase")),
                    else_=literal("Supplier Payment"),
                ).label("category"),
                func.coalesce(Supplier.name, literal("")).label("description"),
                Payment.amount.label("amount"),
                func.coalesce(SupplierDebt.currency, purchase.currency, literal("USD")).label("currency"),
                func.coalesce(SupplierDebt.exchange_rate, purchase.exchange_rate, literal(1)).label("exchange_rate"),
                Payment.payment_method.label("payment_method"),
                func.coalesce(User.full_name, literal("")).label("created_by_name"),
                Payment.created_at.label("created_at"),
            )
            .select_from(Payment)
            .outerjoin(SupplierDebt, SupplierDebt.id == Payment.supplier_debt_id)
            .outerjoin(purchase, purchase.document_no == Payment.reference_no)
            .outerjoin(Supplier, Supplier.id == Payment.supplier_id)
            .outerjoin(User, User.id == Payment.created_by)
            .where(Payment.payment_type.in_(("STOCK_IN_PAYMENT", "SUPPLIER_DEBT_PAYMENT")))
        )

    def finance_ledger_stmt(self) -> select:
        """Combined income + expense ledger (cash basis) used by both the Finance
        Report table and the Dashboard income/expense chart + KPIs, so the two
        views always reconcile.

        Income = customer cash actually received; Expense = operating expenses
        plus cash paid to suppliers."""
        return self._finance_income_stmt().union_all(
            self._finance_expense_stmt(),
            self._finance_supplier_payment_stmt(),
        )

    async def finance_entries(
        self,
        *,
        q: str | None,
        entry_type: str | None,
        start: date | None,
        end: date | None,
        page: int,
        limit: int,
    ) -> tuple[list[dict], int]:
        """Combined income + expense ledger table with date/type/search filters."""
        start_at, end_at = _range(start, end)
        if start is None and end is None:
            # No period selected (frontend date picker cleared): report
            # everything instead of _range's last-30-days fallback.
            start_at = _day_start(date(2000, 1, 1))
            end_at = _day_start(datetime.now(timezone.utc).date() + timedelta(days=1))
        union = self.finance_ledger_stmt().subquery()

        # Accept INCOME|EXPENSE and lowercase variants.
        normalized_type = entry_type.strip().lower() if entry_type else None

        def apply_filters(target):
            target = target.where(union.c.entry_date >= start_at, union.c.entry_date < end_at)
            if normalized_type:
                target = target.where(union.c.entry_type == normalized_type)
            if q:
                pattern = f"%{q.strip()}%"
                target = target.where(
                    union.c.reference.ilike(pattern) | union.c.description.ilike(pattern)
                )
            return target

        rows_stmt = apply_filters(select(union)).order_by(
            union.c.entry_date.desc(), union.c.created_at.desc(), union.c.id
        )
        count_stmt = apply_filters(select(func.count()).select_from(union))
        total = (await self.session.execute(count_stmt)).scalar_one()
        rows = (await self.session.execute(rows_stmt.offset((page - 1) * limit).limit(limit))).all()
        data = [
            {
                "id": row.id,
                "date": row.entry_date,
                "type": row.entry_type,
                "reference": row.reference,
                "category": row.category,
                "description": row.description,
                "amount": Decimal(row.amount),
                "currency": row.currency,
                "exchange_rate": row.exchange_rate,
                "payment_method": row.payment_method or None,
                "paymentMethod": row.payment_method or None,
                "created_by_name": row.created_by_name,
                "user": row.created_by_name,
                "created_at": row.created_at,
            }
            for row in rows
        ]
        return data, int(total)

    # -------------------------------------------------------- create expense

    async def create_expense(self, *, payload: ExpenseCreate, actor: User) -> Expense:
        """Record one operating expense (Finance Report only) with audit."""
        from app.modules.accounting.service import assert_period_open

        await assert_period_open(
            self.session, on_date=payload.date, entity="Expense"
        )
        amount = payload.amount.quantize(Q2)
        if amount <= 0:
            raise ValidationError("Expense amount must be greater than zero")
        expense = Expense(
            expense_date=payload.date,
            category=payload.category.strip(),
            description=(payload.description or "").strip() or None,
            reference=(payload.reference or "").strip() or None,
            amount=amount,
            payment_method=payload.payment_method,
            currency=payload.currency,
            exchange_rate=payload.exchange_rate,
            created_by=actor.id,
        )
        self.session.add(expense)
        await self.session.flush()
        await record_audit(
            self.session,
            action="CREATE",
            module="reports",
            user_id=actor.id,
            entity_type="Expense",
            entity_id=expense.id,
            new_values={
                "expense_date": payload.date.isoformat(),
                "category": expense.category,
                "description": expense.description,
                "amount": str(amount),
                "payment_method": expense.payment_method,
            },
        )
        await self.session.commit()
        return expense

    # ------------------------------------------------------- returns history

    @staticmethod
    def _sale_return_items_agg():
        """Per-return item count + restocked quantity (restock=True lines)."""
        return (
            select(
                SaleReturnItem.sale_return_id.label("return_id"),
                func.count().label("item_count"),
                func.coalesce(
                    func.sum(
                        case((SaleReturnItem.restock.is_(True), SaleReturnItem.quantity), else_=literal(0))
                    ),
                    0,
                ).label("restocked_quantity"),
            )
            .group_by(SaleReturnItem.sale_return_id)
            .subquery()
        )

    async def sale_returns_report(
        self,
        *,
        q: str | None,
        start: date | None,
        end: date | None,
        page: int,
        limit: int,
    ) -> tuple[list[dict], int]:
        """Customer-return history: one row per immutable sale_returns doc."""
        start_at, end_at = _range(start, end)
        items_agg = self._sale_return_items_agg()

        def apply_filters(target):
            target = target.where(SaleReturn.return_date >= start_at, SaleReturn.return_date < end_at)
            if q:
                term = f"%{q.strip()}%"
                target = target.where(
                    or_(
                        SaleReturn.return_no.ilike(term),
                        Sale.invoice_no.ilike(term),
                        Customer.name.ilike(term),
                        SaleReturn.reason.ilike(term),
                    )
                )
            return target

        def base_query():
            return (
                select(
                    SaleReturn.id,
                    SaleReturn.return_no,
                    SaleReturn.sale_id,
                    SaleReturn.return_date,
                    SaleReturn.refund_amount,
                    SaleReturn.reason,
                    SaleReturn.reversed_at,
                    SaleReturn.reversal_reason,
                    Sale.invoice_no.label("sale_no"),
                    Customer.name.label("customer_name"),
                    User.full_name.label("user_name"),
                    items_agg.c.item_count,
                    items_agg.c.restocked_quantity,
                )
                .select_from(SaleReturn)
                .join(Sale, Sale.id == SaleReturn.sale_id)
                .join(Customer, Customer.id == Sale.customer_id, isouter=True)
                .join(User, User.id == SaleReturn.created_by, isouter=True)
                .join(items_agg, items_agg.c.return_id == SaleReturn.id, isouter=True)
            )

        stmt = apply_filters(base_query())
        count_stmt = apply_filters(
            select(func.count())
            .select_from(SaleReturn)
            .join(Sale, Sale.id == SaleReturn.sale_id)
            # Filters reference Customer.name — join it (outer) to avoid a
            # cartesian product in the count.
            .join(Customer, Customer.id == Sale.customer_id, isouter=True)
        )
        total = (await self.session.execute(count_stmt)).scalar_one()
        rows = await self.session.execute(
            stmt.order_by(SaleReturn.return_date.desc(), SaleReturn.return_no)
            .offset((page - 1) * limit)
            .limit(limit)
        )
        data = [
            {
                "return_id": row.id,
                "return_no": row.return_no,
                "sale_id": row.sale_id,
                "sale_no": row.sale_no,
                "return_date": row.return_date,
                "customer_name": row.customer_name,
                "item_count": int(row.item_count or 0),
                "refund_amount": Decimal(row.refund_amount),
                "restocked_quantity": Decimal(row.restocked_quantity or 0),
                "reason": row.reason,
                "user_name": row.user_name,
                "reversed_at": row.reversed_at,
                "reversal_reason": row.reversal_reason,
            }
            for row in rows.all()
        ]
        return data, total

    @staticmethod
    def _purchase_return_items_agg():
        """Per-return item count for supplier-return history."""
        return (
            select(
                PurchaseReturnItem.purchase_return_id.label("return_id"),
                func.count().label("item_count"),
            )
            .group_by(PurchaseReturnItem.purchase_return_id)
            .subquery()
        )

    async def purchase_returns_report(
        self,
        *,
        q: str | None,
        start: date | None,
        end: date | None,
        page: int,
        limit: int,
    ) -> tuple[list[dict], int]:
        """Supplier-return history: one row per immutable purchase_returns doc."""
        start_at, end_at = _range(start, end)
        items_agg = self._purchase_return_items_agg()

        def apply_filters(target):
            target = target.where(PurchaseReturn.return_date >= start_at, PurchaseReturn.return_date < end_at)
            if q:
                term = f"%{q.strip()}%"
                target = target.where(
                    or_(
                        PurchaseReturn.return_no.ilike(term),
                        StockTransaction.document_no.ilike(term),
                        Supplier.name.ilike(term),
                        PurchaseReturn.reason.ilike(term),
                    )
                )
            return target

        def base_query():
            return (
                select(
                    PurchaseReturn.id,
                    PurchaseReturn.return_no,
                    PurchaseReturn.stock_transaction_id,
                    PurchaseReturn.return_date,
                    PurchaseReturn.refund_amount,
                    PurchaseReturn.debt_reduction,
                    PurchaseReturn.credit_amount,
                    PurchaseReturn.reason,
                    PurchaseReturn.reversed_at,
                    PurchaseReturn.reversal_reason,
                    StockTransaction.document_no,
                    Supplier.name.label("supplier_name"),
                    User.full_name.label("user_name"),
                    items_agg.c.item_count,
                )
                .select_from(PurchaseReturn)
                .join(
                    StockTransaction,
                    StockTransaction.id == PurchaseReturn.stock_transaction_id,
                )
                .join(Supplier, Supplier.id == PurchaseReturn.supplier_id, isouter=True)
                .join(User, User.id == PurchaseReturn.created_by, isouter=True)
                .join(items_agg, items_agg.c.return_id == PurchaseReturn.id, isouter=True)
            )

        stmt = apply_filters(base_query())
        count_stmt = apply_filters(
            select(func.count())
            .select_from(PurchaseReturn)
            .join(StockTransaction, StockTransaction.id == PurchaseReturn.stock_transaction_id)
            # Filters reference Supplier.name — join it (outer) to avoid a
            # cartesian product in the count.
            .join(Supplier, Supplier.id == PurchaseReturn.supplier_id, isouter=True)
        )
        total = (await self.session.execute(count_stmt)).scalar_one()
        rows = await self.session.execute(
            stmt.order_by(PurchaseReturn.return_date.desc(), PurchaseReturn.return_no)
            .offset((page - 1) * limit)
            .limit(limit)
        )
        data = [
            {
                "return_id": row.id,
                "return_no": row.return_no,
                "stock_transaction_id": row.stock_transaction_id,
                "document_no": row.document_no,
                "return_date": row.return_date,
                "supplier_name": row.supplier_name,
                "item_count": int(row.item_count or 0),
                "refund_amount": Decimal(row.refund_amount),
                "debt_reduction": Decimal(row.debt_reduction),
                "credit_amount": Decimal(row.credit_amount),
                "reason": row.reason,
                "user_name": row.user_name,
                "reversed_at": row.reversed_at,
                "reversal_reason": row.reversal_reason,
            }
            for row in rows.all()
        ]
        return data, total

    async def payments_ledger(
        self,
        *,
        q: str | None,
        start: date | None,
        end: date | None,
        payment_type: str | None,
        payment_method: str | None,
        currency: str | None,
        customer_id: uuid.UUID | None,
        supplier_id: uuid.UUID | None,
        page: int,
        limit: int,
    ) -> tuple[list[dict], int]:
        """Finance → Payments ledger (spec §5): one row per immutable payment
        tender — sale payments, customer/supplier debt payments, sale-return
        refunds and supplier-return credits. Read-only; no second ledger."""
        start_at, end_at = _range(start, end)

        def apply_filters(target):
            target = target.where(Payment.created_at >= start_at, Payment.created_at < end_at)
            if q:
                term = f"%{q.strip()}%"
                target = target.where(
                    or_(
                        Payment.payment_no.ilike(term),
                        Payment.reference_no.ilike(term),
                        Sale.invoice_no.ilike(term),
                        Customer.name.ilike(term),
                        Supplier.name.ilike(term),
                    )
                )
            if payment_type:
                target = target.where(Payment.payment_type == payment_type.strip().upper())
            if payment_method:
                target = target.where(Payment.payment_method == payment_method.strip().upper())
            if currency:
                target = target.where(Payment.currency == currency.strip().upper())
            if customer_id is not None:
                target = target.where(Payment.customer_id == customer_id)
            if supplier_id is not None:
                target = target.where(Payment.supplier_id == supplier_id)
            return target

        def base_query():
            return (
                select(
                    Payment.id,
                    Payment.payment_no,
                    Payment.created_at,
                    Payment.payment_type,
                    Payment.payment_method,
                    Payment.amount,
                    Payment.currency,
                    Payment.exchange_rate,
                    Payment.document_currency,
                    Payment.tendered_currency,
                    Payment.tendered_amount,
                    Payment.reversal_of_id,
                    Payment.reversed_at,
                    Payment.reversal_reason,
                    Payment.reference_no,
                    Payment.note,
                    Customer.name.label("customer_name"),
                    Supplier.name.label("supplier_name"),
                    Sale.invoice_no.label("sale_invoice_no"),
                    User.full_name.label("user_name"),
                )
                .select_from(Payment)
                .join(Customer, Customer.id == Payment.customer_id, isouter=True)
                .join(Supplier, Supplier.id == Payment.supplier_id, isouter=True)
                .join(Sale, Sale.id == Payment.sale_id, isouter=True)
                .join(User, User.id == Payment.created_by, isouter=True)
            )

        stmt = apply_filters(base_query())
        count_stmt = apply_filters(
            select(func.count())
            .select_from(Payment)
            .join(Customer, Customer.id == Payment.customer_id, isouter=True)
            .join(Supplier, Supplier.id == Payment.supplier_id, isouter=True)
            .join(Sale, Sale.id == Payment.sale_id, isouter=True)
        )
        total = (await self.session.execute(count_stmt)).scalar_one()
        rows = await self.session.execute(
            stmt.order_by(Payment.created_at.desc(), Payment.payment_no)
            .offset((page - 1) * limit)
            .limit(limit)
        )
        data = [
            {
                "id": row.id,
                "payment_no": row.payment_no,
                "payment_date": row.created_at,
                "payment_type": row.payment_type,
                "payment_method": row.payment_method,
                "amount": Decimal(row.amount),
                "currency": row.currency,
                "exchange_rate": Decimal(row.exchange_rate) if row.exchange_rate is not None else None,
                "document_currency": row.document_currency,
                "tendered_currency": row.tendered_currency,
                "tendered_amount": (
                    Decimal(row.tendered_amount) if row.tendered_amount is not None else None
                ),
                "reversal_of_id": row.reversal_of_id,
                "reversed_at": row.reversed_at,
                "reversal_reason": row.reversal_reason,
                "reference_no": row.reference_no,
                "customer_name": row.customer_name,
                "supplier_name": row.supplier_name,
                "sale_invoice_no": row.sale_invoice_no,
                "note": row.note,
                "user_name": row.user_name,
            }
            for row in rows.all()
        ]
        return data, total

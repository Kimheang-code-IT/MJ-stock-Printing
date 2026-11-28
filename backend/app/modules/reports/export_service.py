"""Read-only operational reporting, separate from posting and settlement services."""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select, func, case
from sqlalchemy.sql.sqltypes import Numeric, Date, DateTime

from app.core.exceptions import AccessDeniedError, NotFoundError, ValidationError
from app.core.permissions import user_has_permission
from app.modules.accounting.models import AccountingPeriod
from app.modules.pos.models import Sale, SaleItem, SaleReturn, Payment
from app.modules.pos.settlement import sale_settlement_expressions
from app.modules.reports.models import Expense
from app.modules.setups.models import Customer, Supplier, CustomerDebt, SupplierDebt, Category, Brand, UnitOfMeasure, ProductUomPrice
from app.modules.stock.models import Product, StockTransaction, StockTransactionItem, PurchaseReturn, StockMovement, StockBalance

LOCAL_ZONE = ZoneInfo("Asia/Phnom_Penh")
MAX_ROWS = 100000


@dataclass
class ReportTable:
    title: str
    columns: list[dict]
    rows: list[dict]
    note: str = ""


def date_window(start: date, end: date):
    if start > end:
        raise ValidationError("Start date must be on or before end date")
    return (
        datetime.combine(start, time.min, LOCAL_ZONE).astimezone(timezone.utc),
        datetime.combine(end + timedelta(days=1), time.min, LOCAL_ZONE).astimezone(timezone.utc),
    )


async def resolve_period(session, period_id, start, end, *, customer_id=None, supplier_id=None):
    if period_id:
        if start or end:
            raise ValidationError("Choose an accounting period OR a custom date range")
        period = await session.get(AccountingPeriod, period_id)
        if not period:
            raise NotFoundError("Accounting period not found")
        return period.start_date, period.end_date, period.period_name
    if not start and not end:
        # Party history (customer/supplier-filtered exports) may cover the full history.
        if customer_id or supplier_id:
            return None, None, "All dates"
        raise ValidationError("Select an accounting period or both start and end dates")
    if not start or not end:
        raise ValidationError("Select an accounting period or both start and end dates")
    date_window(start, end)
    return start, end, "Custom dates"


def _column(expression):
    key = expression.key
    kind = "text"
    if isinstance(expression.type, Numeric):
        kind = "number" if any(part in key for part in ("quantity", "height", "width", "area", "rate", "factor")) else "money"
    elif isinstance(expression.type, (Date, DateTime)):
        kind = "date"
    # The General Report supplies explicit per-currency, per-status totals.
    return {"key": key, "label": key.replace("_", " ").title(), "type": kind, "total": False}


class ReportExportService:
    def __init__(self, session, actor):
        self.session, self.actor = session, actor
        self.row_count = 0

    async def _table(self, title, permission, statement, date_column, fields, start, end, note=""):
        if not user_has_permission(self.actor, permission):
            raise AccessDeniedError(f"Export requires {permission}")
        if start is not None:
            begin, finish = date_window(start, end)
            if date_column is not None:
                bounds = (start, end + timedelta(days=1)) if isinstance(date_column.type, Date) and not isinstance(date_column.type, DateTime) else (begin, finish)
                statement = statement.where(date_column >= bounds[0], date_column < bounds[1])
        # No silent truncation. One snapshot and stable order cover every row.
        result = await self.session.execute(statement.limit(MAX_ROWS - self.row_count + 1))
        rows = [dict(row) for row in result.mappings()]
        self.row_count += len(rows)
        if self.row_count > MAX_ROWS:
            raise ValidationError("Export exceeds 100,000 rows. Select a shorter period.")
        return ReportTable(title, [_column(field) for field in fields], rows, note)

    async def tables(self, *, scope, customer_id, supplier_id, start, end):
        if customer_id and supplier_id:
            raise ValidationError("Choose a customer OR a supplier")
        if scope == "customer" and not customer_id or scope == "supplier" and not supplier_id:
            raise ValidationError("Select a customer/supplier for this history")
        if scope in ("customer", "supplier"):
            permission = "customer.view" if scope == "customer" else "supplier.view"
            if not user_has_permission(self.actor, permission):
                raise AccessDeniedError(f"Export requires {permission}")
        if customer_id and scope not in ("customer", "sales", "receivables", "payments"):
            raise ValidationError("Customer filter is not available for this report")
        if supplier_id and scope not in ("supplier", "purchases", "payables", "payments"):
            raise ValidationError("Supplier filter is not available for this report")
        tables = []

        async def add(title, permission, fields, statement, stamp, note=""):
            tables.append(await self._table(title, permission, statement, stamp, fields, start, end, note))

        if scope in ("all", "sales", "customer"):
            paid, remaining, payment_status, _ = sale_settlement_expressions()
            fields = [Sale.invoice_no, Sale.sale_date, Customer.name.label("customer"), Sale.currency,
                      Sale.exchange_rate, Sale.subtotal, Sale.delivery_price, Sale.grand_total,
                      paid.label("paid_amount"), remaining.label("debt_amount"), payment_status.label("payment_status"), Sale.sale_status, Sale.note]
            statement = select(*fields).join(Customer, Customer.id == Sale.customer_id)
            if customer_id:
                statement = statement.where(Sale.customer_id == customer_id)
            await add("Sales", "report.sales", fields, statement.order_by(Sale.sale_date, Sale.id), Sale.sale_date,
                      "Original document totals; paid and debt values are current at export time.")
            fields = [Sale.invoice_no, Sale.currency, SaleItem.product_name, SaleItem.uom_code, SaleItem.uom_factor, SaleItem.height, SaleItem.width,
                      SaleItem.area_m2, SaleItem.quantity, SaleItem.unit_price, SaleItem.line_total, SaleItem.returned_quantity]
            statement = select(*fields).select_from(SaleItem).join(Sale, Sale.id == SaleItem.sale_id)
            if customer_id:
                statement = statement.where(Sale.customer_id == customer_id)
            await add("Sale Lines", "report.sales", fields, statement.order_by(Sale.sale_date, Sale.id, SaleItem.id), Sale.sale_date)
            fields = [SaleReturn.return_no, SaleReturn.return_date, Sale.invoice_no, Customer.name.label("customer"),
                      Sale.currency, SaleReturn.refund_amount,
                      case((SaleReturn.reversed_at.is_not(None), "REVERSED"), else_="ACTIVE").label("status"),
                      SaleReturn.reversed_at, SaleReturn.reversal_reason, SaleReturn.reason]
            statement = select(*fields).select_from(SaleReturn).join(Sale, Sale.id == SaleReturn.sale_id).join(Customer, Customer.id == Sale.customer_id)
            if customer_id:
                statement = statement.where(Sale.customer_id == customer_id)
            await add("Sales Returns", "report.sales", fields, statement.order_by(SaleReturn.return_date, SaleReturn.id), SaleReturn.return_date)

        if scope in ("all", "purchases", "supplier"):
            amounts = select(StockTransactionItem.stock_transaction_id,
                             func.sum(StockTransactionItem.line_total).label("subtotal")).group_by(StockTransactionItem.stock_transaction_id).subquery()
            fields = [StockTransaction.document_no, StockTransaction.transaction_date, Supplier.name.label("supplier"),
                      StockTransaction.currency, StockTransaction.exchange_rate, StockTransaction.status,
                      amounts.c.subtotal, StockTransaction.tax_amount,
                      (func.coalesce(amounts.c.subtotal, 0) + StockTransaction.tax_amount).label("total"),
                      StockTransaction.reference_no, StockTransaction.note]
            statement = select(*fields).select_from(StockTransaction).outerjoin(Supplier, Supplier.id == StockTransaction.supplier_id).outerjoin(amounts, amounts.c.stock_transaction_id == StockTransaction.id).where(StockTransaction.transaction_type == "STOCK_IN")
            if supplier_id:
                statement = statement.where(StockTransaction.supplier_id == supplier_id)
            await add("Purchases", "report.purchase", fields, statement.order_by(StockTransaction.transaction_date, StockTransaction.id), StockTransaction.transaction_date,
                      "Includes draft/cancelled status; only CONFIRMED documents have posted stock and AP effects.")
            fields = [StockTransaction.document_no, StockTransaction.currency, StockTransaction.status,
                      func.coalesce(StockTransactionItem.description, Product.name).label("description"),
                      StockTransactionItem.height, StockTransactionItem.width, StockTransactionItem.area_m2,
                      StockTransactionItem.quantity, StockTransactionItem.unit_cost, StockTransactionItem.line_total, StockTransactionItem.returned_quantity]
            statement = select(*fields).select_from(StockTransactionItem).join(StockTransaction, StockTransaction.id == StockTransactionItem.stock_transaction_id).outerjoin(Product, Product.id == StockTransactionItem.product_id).where(StockTransaction.transaction_type == "STOCK_IN")
            if supplier_id:
                statement = statement.where(StockTransaction.supplier_id == supplier_id)
            await add("Purchase Lines", "report.purchase", fields, statement.order_by(StockTransaction.transaction_date, StockTransaction.id, StockTransactionItem.id), StockTransaction.transaction_date)
            fields = [PurchaseReturn.return_no, PurchaseReturn.return_date, StockTransaction.document_no, Supplier.name.label("supplier"),
                      StockTransaction.currency, PurchaseReturn.refund_amount, PurchaseReturn.debt_reduction, PurchaseReturn.credit_amount,
                      case((PurchaseReturn.reversed_at.is_not(None), "REVERSED"), else_="ACTIVE").label("status"),
                      PurchaseReturn.reversed_at, PurchaseReturn.reversal_reason, PurchaseReturn.reason]
            statement = select(*fields).select_from(PurchaseReturn).join(StockTransaction, StockTransaction.id == PurchaseReturn.stock_transaction_id).outerjoin(Supplier, Supplier.id == PurchaseReturn.supplier_id)
            if supplier_id:
                statement = statement.where(PurchaseReturn.supplier_id == supplier_id)
            await add("Purchase Returns", "report.purchase", fields, statement.order_by(PurchaseReturn.return_date, PurchaseReturn.id), PurchaseReturn.return_date)

        if scope in ("all", "receivables", "customer"):
            fields = [CustomerDebt.invoice_no, Sale.sale_date, Customer.name.label("customer"), CustomerDebt.currency,
                      CustomerDebt.original_amount, CustomerDebt.paid_amount, CustomerDebt.remaining_amount, CustomerDebt.due_date, CustomerDebt.status]
            statement = select(*fields).select_from(CustomerDebt).join(Sale, Sale.id == CustomerDebt.sale_id).join(Customer, Customer.id == CustomerDebt.customer_id)
            if customer_id:
                statement = statement.where(CustomerDebt.customer_id == customer_id)
            await add("Receivables", "report.customer_debt", fields, statement.order_by(Sale.sale_date, CustomerDebt.id), Sale.sale_date,
                      "Invoices originated in the selected period; balances are CURRENT, not historical period-end balances.")
        if scope in ("all", "payables", "supplier"):
            fields = [SupplierDebt.document_no, StockTransaction.transaction_date, Supplier.name.label("supplier"), SupplierDebt.currency,
                      SupplierDebt.original_amount, SupplierDebt.paid_amount, SupplierDebt.remaining_amount, SupplierDebt.due_date, SupplierDebt.status]
            statement = select(*fields).select_from(SupplierDebt).join(StockTransaction, StockTransaction.id == SupplierDebt.stock_transaction_id).join(Supplier, Supplier.id == SupplierDebt.supplier_id)
            if supplier_id:
                statement = statement.where(SupplierDebt.supplier_id == supplier_id)
            await add("Payables", "report.supplier_debt", fields, statement.order_by(StockTransaction.transaction_date, SupplierDebt.id), StockTransaction.transaction_date,
                      "Purchases originated in the selected period; balances are CURRENT, not historical period-end balances.")
        if scope in ("all", "payments", "customer", "supplier"):
            fields = [Payment.payment_no, Payment.created_at, Payment.payment_type, Payment.payment_method,
                      Customer.name.label("customer"), Supplier.name.label("supplier"), Payment.reference_no,
                      func.coalesce(Payment.document_currency, Payment.currency, "USD").label("currency"), Payment.amount, Payment.exchange_rate, Payment.document_currency,
                      Payment.tendered_currency, Payment.tendered_amount, Payment.reversal_of_id, Payment.reversed_at, Payment.reversal_reason, Payment.note]
            statement = select(*fields).select_from(Payment).outerjoin(Customer, Customer.id == Payment.customer_id).outerjoin(Supplier, Supplier.id == Payment.supplier_id)
            if customer_id:
                statement = statement.where(Payment.customer_id == customer_id)
            if supplier_id:
                statement = statement.where(Payment.supplier_id == supplier_id)
            await add("Payments", "report.finance", fields, statement.order_by(Payment.created_at, Payment.id), Payment.created_at,
                      "Payment date basis. Includes compensating reversals. Payment types distinguish receipts, settlements and refunds; tendered currencies must be read separately.")
        if scope in ("all", "expenses"):
            fields = [Expense.expense_date, Expense.reference, Expense.category, Expense.description, Expense.currency, Expense.exchange_rate, Expense.amount, Expense.payment_method]
            await add("Expenses", "report.finance", fields, select(*fields).order_by(Expense.expense_date, Expense.id), Expense.expense_date)
        if scope in ("all", "inventory"):
            fields = [StockMovement.created_at, StockMovement.document_no, Product.name.label("product"),
                      StockMovement.movement_type, StockMovement.quantity_delta, StockMovement.unit_cost,
                      StockMovement.reference_type, StockMovement.reference_id, StockMovement.note]
            await add("Stock Movements", "stock.view", fields,
                      select(*fields).select_from(StockMovement).join(Product, Product.id == StockMovement.product_id).order_by(StockMovement.created_at, StockMovement.id), StockMovement.created_at,
                      "Movement posting date; quantity is in base units and unit cost is USD. Not a period-end stock valuation.")
        if scope == "all":
            note = "CURRENT master data at export time, included for reference; not filtered to the selected transaction period."
            definitions = [
                ("Customers", "customer.view", [Customer.code, Customer.name, Customer.phone, Customer.address, Customer.note], Customer),
                ("Suppliers", "supplier.view", [Supplier.code, Supplier.name, Supplier.company_name, Supplier.phone, Supplier.address, Supplier.contact_person, Supplier.note], Supplier),
                ("Categories", "category.view", [Category.code, Category.name, Category.description], Category),
                ("Brands", "brand.view", [Brand.code, Brand.name, Brand.description], Brand),
                ("Units of Measure", "uom.view", [UnitOfMeasure.code, UnitOfMeasure.name, UnitOfMeasure.symbol, UnitOfMeasure.category], UnitOfMeasure),
            ]
            for title, permission, fields, model in definitions:
                await add(title, permission, fields, select(*fields).order_by(model.code, model.id), None, note)
            fields = [Product.sku, Product.name, Product.base_uom_id, Product.purchase_uom_id, Product.sale_uom_id,
                      Product.cost_price, Product.selling_price, Product.minimum_stock,
                      StockBalance.quantity, StockBalance.average_cost, Product.status]
            await add("Current Inventory", "stock.view", fields,
                      select(*fields).select_from(Product).outerjoin(StockBalance, StockBalance.product_id == Product.id).order_by(Product.name, Product.id), None,
                      "CURRENT base-unit stock snapshot at export time. Costs are USD. Not historical closing stock.")
            fields = [Product.name.label("product"), UnitOfMeasure.code.label("uom"), ProductUomPrice.factor_to_base, ProductUomPrice.sale_price, ProductUomPrice.is_default_sale]
            await add("Product UOM Prices", "stock.view", fields,
                      select(*fields).select_from(ProductUomPrice).join(Product, Product.id == ProductUomPrice.product_id).join(UnitOfMeasure, UnitOfMeasure.id == ProductUomPrice.uom_id).order_by(Product.name, UnitOfMeasure.code), None, note)
        if not tables:
            raise ValidationError("Unknown report scope")
        return [self.summary(tables), *tables]

    @staticmethod
    def summary(tables):
        rows = []
        for table in tables:
            rows.append({"report": table.title, "metric": "Rows", "currency": "", "value": len(table.rows), "basis": table.note})
            # Sum only additive money, per currency and lifecycle/type. Rates,
            # unit prices and tendered amounts are never summed as revenue.
            for key in ("grand_total", "total", "line_total", "refund_amount", "remaining_amount", "amount"):
                if not any(col["key"] == key for col in table.columns):
                    continue
                totals = {}
                for row in table.rows:
                    group = (row.get("currency", ""), row.get("status", ""), row.get("payment_type", ""))
                    totals[group] = totals.get(group, Decimal(0)) + Decimal(str(row.get(key) or 0))
                for (currency, status, payment_type), value in sorted(totals.items()):
                    rows.append({"report": table.title, "metric": key.replace("_", " ").title(), "currency": currency,
                                 "value": value, "basis": " · ".join(filter(None, (status, payment_type, table.note)))})
        columns = [{"key": key, "label": label, "type": "number" if key == "value" else "text", "total": False}
                   for key, label in (("report", "Report"), ("metric", "Metric"), ("currency", "Currency"), ("value", "Value"), ("basis", "Basis / limitations"))]
        return ReportTable("General Report", columns, rows,
                           "Operational reports only. Separate metrics are not additive across sheets. No GL or audited financial statements.")

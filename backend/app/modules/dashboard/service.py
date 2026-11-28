"""Dashboard aggregation service — spec section 2.1.1.

Definitions (aligned with the Finance Report ledger, spec 2.1.10):
- Income        = customer cash actually received in the period (checkout
                  tenders + customer-debt collections) — the same cash-basis
                  ledger the Finance Report table sums.
- Expense       = operating expenses (Add Expense) + cash paid to suppliers
                  in the period.
- Gross Profit  = (confirmed sale grand totals net of refunds) - COGS, where
                  COGS is the sold unit cost net of restocked sale returns.
- Damage Loss   = sum of |quantity_delta| x unit_cost over DAMAGE movements
                  in the period.
- Net Income    = Gross Profit - Damage Loss - Expense (finance "net_result"),
                  only when visible.
- Debts         = open remaining balances (all time).
- Chart Debt    = customer AR only (Accounts Receivable). Each point is the                  reconstructed outstanding customer balance at the END of that
                  day: debts issued by that day (linked Sale.sale_date), minus
                  immutable debt payments effective by that day (reversal rows
                  carry a negative amount, so they subtract from the day the
                  reversal was posted), minus sale-return refunds effective by
                  that day. Supplier AP is deliberately excluded. Limitation:
                  invoice edits rewrite original_amount in place (no amount
                  history), so past points use the current original_amount;
                  return refunds that exceeded the open balance are clamped
                  at zero rather than negative.
- Chart Supplier Debt = supplier AP only (Accounts Payable), reconstructed the
                  same way: debts issued by Stock In transaction date, minus
                  SUPPLIER_DEBT_PAYMENT rows effective by that day (reversals
                  net out), minus purchase-return debt reductions. Supplier
                  return credits (money owed back to the buyer) are excluded.- Sales This Month / Today counts are calendar-based (UTC), independent of
                  the selected reporting period.
- Pending Delivery Notes = notes not yet DELIVERED/CANCELLED (all time).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ValidationError
from app.core.permissions import user_has_permission
from app.modules.auth.models import User
from app.modules.setups.models import Customer, CustomerDebt, SupplierDebt
from app.modules.stock.models import PurchaseReturn
from app.modules.pos.models import Payment, Sale, SaleItem, SaleReturn, SaleReturnItem
from app.modules.reports.service import ReportsService
from app.modules.stock.models import (
    Product,
    StockBalance,
    StockMovement,
    StockTransaction,
)


def _day_start(value: date) -> datetime:
    return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)


def _usd(expression, currency_col, rate_col):
    """Normalize a money expression recorded in a document currency to USD
    (KHR rows divide by the exchange rate applied on the document; USD rows
    pass through). Same rule as the Finance Report — aggregates must never
    mix raw amounts across currencies."""
    return case((currency_col == "KHR", expression / rate_col), else_=expression)


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _balance_series(start: date, end: date, issued: dict, *deductions: dict) -> dict:
    """Cumulative end-of-day balance from day-keyed events (shared by the AR
    and AP reconstructions): `issued` raises the balance, every `deductions`
    map lowers it. The walk starts from ALL events before the chart window and
    the balance is clamped at zero (over-refunds must not plot negative debt)."""
    event_days: set = set(issued)
    for events in deductions:
        event_days |= set(events)
    running = Decimal("0")
    for day in sorted(event_days):
        if day >= start:
            break
        running += issued.get(day, Decimal("0")) - sum(events.get(day, Decimal("0")) for events in deductions)
    balance: dict = {}
    day = start
    while day <= end:
        running += issued.get(day, Decimal("0")) - sum(events.get(day, Decimal("0")) for events in deductions)
        balance[day] = max(Decimal("0.00"), running)
        day += timedelta(days=1)
    return balance


def resolve_period(*, period: str, start: date | None, end: date | None) -> tuple[date, date]:
    """Supported periods: 7d (default), month, custom(start,end)."""
    today = _today()
    if period == "month":
        first = today.replace(day=1)
        return first, today
    if period == "custom":
        if start is None or end is None:
            raise ValueError("Custom period requires startDate and endDate")
        if start > end:
            start, end = end, start
        return start, end
    return today - timedelta(days=6), today


class DashboardService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ------------------------------------------------------------ aggregates

    async def _sales_stats(self, start_at: datetime, end_at: datetime) -> tuple[Decimal, int]:
        """(grand total net of refunds, count) of confirmed sales in [start_at, end_at).

        Income is net of sale-return refunds so Dashboard and Finance Report
        agree on the same period (spec 2.1.10 income statement)."""
        result = await self.session.execute(
            select(
                func.coalesce(func.sum(_usd(Sale.grand_total, Sale.currency, Sale.exchange_rate)), 0),
                func.count(Sale.id),
            ).where(
                Sale.sale_date >= start_at, Sale.sale_date < end_at
            )
        )
        total, count = result.one()
        refunds = await self._return_refunds(start_at, end_at)
        return Decimal(total) - refunds, int(count)

    async def _sales_this_month(self) -> tuple[int, Decimal]:
        """Calendar month-to-date (UTC) sales count and amount."""
        month_start = _day_start(_today().replace(day=1))
        amount, count = await self._sales_stats(month_start, _day_start(_today() + timedelta(days=1)))
        return count, amount

    async def _ledger_totals(self, start_at: datetime, end_at: datetime) -> tuple[Decimal, Decimal]:
        """(income, expense) over the Finance Report ledger in the period.

        Cash basis, matching the Finance Report exactly: income is customer
        cash actually received (checkout tenders + debt collections); expense is
        operating expenses plus cash paid to suppliers. Both aggregates run over
        the same statement the Finance Report table uses, so the Dashboard chart
        and KPI cards always reconcile with it (spec 2.1.10)."""
        ledger = ReportsService(self.session).finance_ledger_stmt().subquery()
        result = await self.session.execute(
            select(
                ledger.c.entry_type,
                func.coalesce(func.sum(_usd(ledger.c.amount, ledger.c.currency, ledger.c.exchange_rate)), 0),
            )
            .where(ledger.c.entry_date >= start_at, ledger.c.entry_date < end_at)
            .group_by(ledger.c.entry_type)
        )
        totals = {row[0]: Decimal(row[1]) for row in result.all()}
        return totals.get("income", Decimal("0")), totals.get("expense", Decimal("0"))

    async def _debt_totals(self) -> tuple[Decimal, Decimal]:
        customer = await self.session.execute(
            select(func.coalesce(func.sum(_usd(CustomerDebt.remaining_amount, CustomerDebt.currency, CustomerDebt.exchange_rate)), 0))
        )
        supplier = await self.session.execute(
            select(func.coalesce(func.sum(_usd(SupplierDebt.remaining_amount, SupplierDebt.currency, SupplierDebt.exchange_rate)), 0))
        )
        return Decimal(customer.scalar_one()), Decimal(supplier.scalar_one())

    async def _loss_totals(self, movement_type: str, start_at: datetime, end_at: datetime) -> Decimal:
        result = await self.session.execute(
            select(func.coalesce(func.sum(-StockMovement.quantity_delta * StockMovement.unit_cost), 0)).where(
                StockMovement.movement_type == movement_type,
                StockMovement.quantity_delta < 0,
                StockMovement.created_at >= start_at,
                StockMovement.created_at < end_at,
            )
        )
        return Decimal(result.scalar_one())

    async def _return_refunds(self, start_at: datetime, end_at: datetime) -> Decimal:
        result = await self.session.execute(
            select(
                func.coalesce(
                    func.sum(_usd(SaleReturn.refund_amount, Sale.currency, Sale.exchange_rate)), 0
                )
            )
            .select_from(SaleReturn)
            .join(Sale, Sale.id == SaleReturn.sale_id)
            .where(
                SaleReturn.return_date >= start_at, SaleReturn.return_date < end_at
            )
        )
        return Decimal(result.scalar_one())

    async def _cogs(self, start_at: datetime, end_at: datetime) -> Decimal:
        """Sold cost for sales in the period, minus cost of restocked returns."""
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
            )
        )
        return Decimal(sold.scalar_one()) - Decimal(restocked.scalar_one())

    # ---------------------------------------------------------------- chart

    async def _ar_day_events(self, end_at: datetime) -> tuple[dict, dict, dict]:
        """Day-keyed event totals for historical customer-AR reconstruction.

        Returns (issued, paid, refunded) maps of `date -> Decimal(USD)`.
        - issued:   customer debts whose linked sale happened on that day
                    (document date), at the debt's current original_amount.
        - paid:     immutable Payment rows linked to a customer debt, on the
                    day they took effect. Reversal rows carry a negative
                    amount, so summing by day nets them out from the day the
                    reversal was posted (no double counting).
        - refunded: sale-return refund amounts on the day of the return.
        """
        issued_rows = await self.session.execute(
            select(
                func.date(Sale.sale_date).label("day"),
                func.coalesce(func.sum(_usd(CustomerDebt.original_amount, CustomerDebt.currency, CustomerDebt.exchange_rate)), 0),
            )
            .select_from(CustomerDebt)
            .join(Sale, Sale.id == CustomerDebt.sale_id)
            .where(Sale.sale_date < end_at)
            .group_by(func.date(Sale.sale_date))
        )
        paid_rows = await self.session.execute(
            select(
                func.date(Payment.created_at).label("day"),
                func.coalesce(
                    func.sum(
                        _usd(
                            Payment.amount,
                            func.coalesce(Payment.currency, CustomerDebt.currency),
                            func.coalesce(Payment.exchange_rate, CustomerDebt.exchange_rate),
                        )
                    ),
                    0,
                ),
            )
            .select_from(Payment)
            .join(CustomerDebt, CustomerDebt.id == Payment.customer_debt_id)
            .where(Payment.created_at < end_at)
            .group_by(func.date(Payment.created_at))
        )
        refunded_rows = await self.session.execute(
            select(
                func.date(SaleReturn.return_date).label("day"),
                func.coalesce(func.sum(_usd(SaleReturn.refund_amount, Sale.currency, Sale.exchange_rate)), 0),
            )
            .select_from(SaleReturn)
            .join(Sale, Sale.id == SaleReturn.sale_id)
            .where(SaleReturn.return_date < end_at)
            .group_by(func.date(SaleReturn.return_date))
        )
        issued = {row.day: Decimal(row[1]) for row in issued_rows.all()}
        paid = {row.day: Decimal(row[1]) for row in paid_rows.all()}
        refunded = {row.day: Decimal(row[1]) for row in refunded_rows.all()}
        return issued, paid, refunded

    async def _ar_series(self, start: date, end: date) -> dict:
        """End-of-day outstanding customer debt (AR only) for each chart day.

        The running balance starts from ALL events before the chart window, so
        every point reflects the historical balance — never the current one.
        The balance is clamped at zero: return refunds that exceeded the open
        balance (already paid invoices) would otherwise plot a negative AR."""
        end_at = _day_start(end + timedelta(days=1))
        issued, paid, refunded = await self._ar_day_events(end_at)
        return _balance_series(start, end, issued, paid, refunded)

    async def _ap_day_events(self, end_at: datetime) -> tuple[dict, dict, dict]:
        """Day-keyed event totals for historical supplier-AP reconstruction.

        Returns (issued, paid, reduced) maps of `date -> Decimal(USD)`.
        - issued:  supplier debts whose linked Stock In happened on that day
                   (document date), at the debt's current original_amount.
        - paid:    SUPPLIER_DEBT_PAYMENT rows linked to a supplier debt on the
                   day they took effect. Stock-in checkout tenders are recorded
                   as this type too; reversal rows carry a negative amount, so
                   summing by day nets them out from the day the reversal was
                   posted. SUPPLIER_RETURN_CREDIT rows (money the supplier owes
                   back, not a debt settlement) are excluded.
        - reduced: purchase-return debt reductions on the day of the return.
        """
        issued_rows = await self.session.execute(
            select(
                func.date(StockTransaction.transaction_date).label("day"),
                func.coalesce(func.sum(_usd(SupplierDebt.original_amount, SupplierDebt.currency, SupplierDebt.exchange_rate)), 0),
            )
            .select_from(SupplierDebt)
            .join(StockTransaction, StockTransaction.id == SupplierDebt.stock_transaction_id)
            .where(StockTransaction.transaction_date < end_at)
            .group_by(func.date(StockTransaction.transaction_date))
        )
        paid_rows = await self.session.execute(
            select(
                func.date(Payment.created_at).label("day"),
                func.coalesce(
                    func.sum(
                        _usd(
                            Payment.amount,
                            func.coalesce(Payment.currency, SupplierDebt.currency),
                            func.coalesce(Payment.exchange_rate, SupplierDebt.exchange_rate),
                        )
                    ),
                    0,
                ),
            )
            .select_from(Payment)
            .join(SupplierDebt, SupplierDebt.id == Payment.supplier_debt_id)
            .where(
                Payment.created_at < end_at,
                Payment.payment_type == "SUPPLIER_DEBT_PAYMENT",
            )
            .group_by(func.date(Payment.created_at))
        )
        reduced_rows = await self.session.execute(
            select(
                func.date(PurchaseReturn.return_date).label("day"),
                func.coalesce(func.sum(_usd(PurchaseReturn.debt_reduction, StockTransaction.currency, StockTransaction.exchange_rate)), 0),
            )
            .select_from(PurchaseReturn)
            .join(StockTransaction, StockTransaction.id == PurchaseReturn.stock_transaction_id)
            .where(PurchaseReturn.return_date < end_at)
            .group_by(func.date(PurchaseReturn.return_date))
        )
        issued = {row.day: Decimal(row[1]) for row in issued_rows.all()}
        paid = {row.day: Decimal(row[1]) for row in paid_rows.all()}
        reduced = {row.day: Decimal(row[1]) for row in reduced_rows.all()}
        return issued, paid, reduced

    async def _ap_series(self, start: date, end: date) -> dict:
        """End-of-day outstanding supplier debt (AP only) for each chart day.

        Same reconstruction rules as _ar_series: never the current balance
        echoed onto past dates; clamped at zero for safety."""
        end_at = _day_start(end + timedelta(days=1))
        issued, paid, reduced = await self._ap_day_events(end_at)
        return _balance_series(start, end, issued, paid, reduced)

    async def _chart_series(self, start: date, end: date) -> list[dict]:
        """Per-day income/expense for the chart, on the Finance Report ledger
        (cash basis) so each point reconciles with the period totals, plus the
        end-of-day outstanding customer debt (AR only, see _ar_series)."""
        start_at, end_at = _day_start(start), _day_start(end + timedelta(days=1))
        ledger = ReportsService(self.session).finance_ledger_stmt().subquery()
        ledger_rows = await self.session.execute(
            select(
                func.date(ledger.c.entry_date).label("day"),
                ledger.c.entry_type,
                func.coalesce(func.sum(_usd(ledger.c.amount, ledger.c.currency, ledger.c.exchange_rate)), 0),
            )
            .where(ledger.c.entry_date >= start_at, ledger.c.entry_date < end_at)
            .group_by(func.date(ledger.c.entry_date), ledger.c.entry_type)
        )
        income: dict = {}
        expense: dict = {}
        for row in ledger_rows.all():
            target = income if row.entry_type == "income" else expense
            target[row.day] = Decimal(row[2])
        count_rows = await self.session.execute(
            select(
                func.date(Sale.sale_date).label("day"),
                func.count(Sale.id),
            )
            .where(Sale.sale_date >= start_at, Sale.sale_date < end_at)
            .group_by(func.date(Sale.sale_date))
        )
        counts = {row.day: int(row[1]) for row in count_rows.all()}
        debt_balance = await self._ar_series(start, end)
        supplier_debt_balance = await self._ap_series(start, end)
        series = []
        day = start
        while day <= end:
            series.append(
                {
                    "date": day,
                    "sales_count": counts.get(day, 0),
                    "income": income.get(day, Decimal("0.00")),
                    "expense": expense.get(day, Decimal("0.00")),
                    "debt": debt_balance.get(day, Decimal("0.00")),
                    "supplier_debt": supplier_debt_balance.get(day, Decimal("0.00")),
                }
            )
            day += timedelta(days=1)
        return series

    # --------------------------------------------------------------- extras

    async def _stock_alerts(self) -> tuple[int, int]:
        """Low stock: 0 < quantity <= minimum_stock (only for tracked products)."""
        result = await self.session.execute(
            select(
                func.coalesce(
                    func.sum(
                        case(
                            (StockBalance.quantity <= 0, 1),
                            else_=0,
                        )
                    ),
                    0,
                ).label("out_of_stock"),
                func.coalesce(
                    func.sum(
                        case(
                            ((StockBalance.quantity > 0) & (StockBalance.quantity <= Product.minimum_stock), 1),
                            else_=0,
                        )
                    ),
                    0,
                ).label("low_stock"),
            )
            .select_from(StockBalance)
            .join(Product, Product.id == StockBalance.product_id)
            .where(Product.status == "ACTIVE", Product.minimum_stock > 0)
        )
        row = result.one()
        return int(row.low_stock), int(row.out_of_stock)

    async def _recent_sales(self) -> list[dict]:
        result = await self.session.execute(
            select(Sale, Customer.name)
            .join(Customer, Customer.id == Sale.customer_id)
            .order_by(Sale.sale_date.desc())
            .limit(5)
        )
        return [
            {
                "id": sale.id,
                "invoice_no": sale.invoice_no,
                "customer_name": name,
                "sale_date": sale.sale_date,
                "grand_total": sale.grand_total,
                "payment_status": sale.payment_status,
            }
            for sale, name in result.all()
        ]

    async def _recent_stock_activity(self) -> list[dict]:
        result = await self.session.execute(
            select(StockMovement, Product.name)
            .join(Product, Product.id == StockMovement.product_id)
            .order_by(StockMovement.created_at.desc())
            .limit(5)
        )
        return [
            {
                "id": movement.id,
                "product_name": name,
                "movement_type": movement.movement_type,
                "quantity_delta": movement.quantity_delta,
                "document_no": movement.document_no,
                "created_at": movement.created_at,
            }
            for movement, name in result.all()
        ]

    async def _top_products(self, start_at: datetime, end_at: datetime) -> list[dict]:
        result = await self.session.execute(
            select(
                SaleItem.product_id,
                Product.name,
                func.coalesce(func.sum(SaleItem.quantity), 0),
                func.coalesce(func.sum(SaleItem.line_total), 0),
            )
            .join(Sale, Sale.id == SaleItem.sale_id)
            .join(Product, Product.id == SaleItem.product_id)
            .where(Sale.sale_date >= start_at, Sale.sale_date < end_at)
            .group_by(SaleItem.product_id, Product.name)
            .order_by(func.sum(SaleItem.quantity).desc())
            .limit(5)
        )
        return [
            {
                "product_id": product_id,
                "product_name": name,
                "quantity_sold": Decimal(quantity),
                "sales_amount": Decimal(amount),
            }
            for product_id, name, quantity, amount in result.all()
        ]

    # ----------------------------------------------------------------- main

    async def summary(self, *, period: str, start: date | None, end: date | None, actor: User) -> dict:
        try:
            period_start, period_end = resolve_period(period=period, start=start, end=end)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

        start_at = _day_start(period_start)
        end_at = _day_start(period_end + timedelta(days=1))
        profit_visible = user_has_permission(actor, "dashboard.view_profit")

        today_start = _day_start(_today())
        today_end = _day_start(_today() + timedelta(days=1))
        today_sales, today_sales_count = await self._sales_stats(today_start, today_end)
        # Income/Expense are the Finance Report ledger totals (cash basis):
        # cash received vs. operating expenses + supplier payments. The chart
        # uses the same ledger so every point reconciles with these KPIs.
        total_income, total_expense = await self._ledger_totals(start_at, end_at)
        # Accrual sales (grand totals net of refunds) drive gross profit, which
        # the Finance Report computes independently of the cash ledger.
        period_sales_total, _period_sales_count = await self._sales_stats(start_at, end_at)
        customer_debt, supplier_debt = await self._debt_totals()
        damage_loss = await self._loss_totals("DAMAGE", start_at, end_at)
        month_sales_count, month_sales_amount = await self._sales_this_month()

        gross_profit: Decimal | None = None
        net_income: Decimal | None = None
        if profit_visible:
            cogs = await self._cogs(start_at, end_at)
            gross_profit = period_sales_total - cogs
            # Net income = gross profit - losses - total expenses
            # (finance net_result, spec 2.1.10).
            net_income = gross_profit - damage_loss - total_expense

        product_count = await self.session.execute(
            select(func.count()).select_from(Product).where(Product.status == "ACTIVE")
        )
        low_stock, out_of_stock = await self._stock_alerts()

        return {
            "period_start": period_start,
            "period_end": period_end,
            "profit_visible": profit_visible,
            "cards": {
                "today_sales": today_sales,
                "today_sales_count": today_sales_count,
                "gross_profit": gross_profit,
                "total_products": int(product_count.scalar_one()),
                "customer_debt": customer_debt,
                "supplier_debt": supplier_debt,
            },
            "chart": await self._chart_series(period_start, period_end),
            "summary": {
                "total_income": total_income,
                "total_expense": total_expense,
                "gross_profit": gross_profit,
                "net_income": net_income,
                "sales_this_month_count": month_sales_count,
                "sales_this_month_amount": month_sales_amount,
                "customer_debt": customer_debt,
                "supplier_debt": supplier_debt,
                "damage_loss": damage_loss,
            },
            "extras": {
                "low_stock_count": low_stock,
                "out_of_stock_count": out_of_stock,
                "recent_sales": await self._recent_sales(),
                "recent_stock_activity": await self._recent_stock_activity(),
                "top_products": await self._top_products(start_at, end_at),
            },
        }

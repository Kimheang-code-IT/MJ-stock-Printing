"""Read-only current settlement over existing payment/debt records.

Sale header amounts can be checkout snapshots. Later AR collections live in
payments/debts; returns reduce debt without becoming cash collected. Signed
original + compensating rows net reversals exactly once.
"""
from sqlalchemy import case, func, select
from sqlalchemy.orm import aliased

from app.modules.pos.models import Payment, Sale
from app.modules.setups.models import CustomerDebt


def sale_settlement_expressions():
    linked_debt = aliased(CustomerDebt)
    linked_sale = func.coalesce(Payment.sale_id, linked_debt.sale_id)
    income_types = ("SALE_PAYMENT", "CUSTOMER_DEBT_PAYMENT")
    collected = (
        select(func.sum(Payment.amount)).select_from(Payment)
        .outerjoin(linked_debt, linked_debt.id == Payment.customer_debt_id)
        .where(linked_sale == Sale.id, Payment.payment_type.in_(income_types))
        .correlate(Sale).scalar_subquery()
    )
    paid = func.coalesce(collected, Sale.paid_amount)
    debt_balance = (
        select(func.sum(CustomerDebt.remaining_amount))
        .where(CustomerDebt.sale_id == Sale.id).correlate(Sale).scalar_subquery()
    )
    remaining = func.coalesce(debt_balance, Sale.debt_amount)
    status = case((remaining <= 0, "PAID"), (paid > 0, "PARTIAL"), else_="UNPAID")
    method = (
        select(Payment.payment_method).select_from(Payment)
        .outerjoin(linked_debt, linked_debt.id == Payment.customer_debt_id)
        .where(linked_sale == Sale.id, Payment.payment_type.in_(income_types),
               Payment.amount > 0, Payment.reversed_at.is_(None), Payment.reversal_of_id.is_(None))
        .order_by(Payment.created_at.desc(), Payment.id.desc()).limit(1)
        .correlate(Sale).scalar_subquery()
    )
    return paid, remaining, status, method


async def current_sale_settlement(session, sale_id):
    paid, remaining, status, method = sale_settlement_expressions()
    return (await session.execute(select(
        paid.label("paid"), remaining.label("remaining"), status.label("status"), method.label("method"),
    ).select_from(Sale).where(Sale.id == sale_id))).one()

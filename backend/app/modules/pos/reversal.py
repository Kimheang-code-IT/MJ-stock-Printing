"""Safe payment reversal (docs/05 — immutable payment model).

A payment is never edited or deleted. Reversing an erroneous payment:

1. refuses closed accounting periods (checked on the payment's own date);
2. locks the original row and refuses a second reversal;
3. restores the outstanding balance it settled (customer debt, supplier debt
   or the sale's own paid/debt figures) in the SAME transaction;
4. marks the original with who/when/why;
5. posts ONE compensating negative row of the same type that points back via
   ``reversal_of_id``, so Finance → Payments nets to the truth without a
   second ledger.

Refund-type rows (``SALE_RETURN_REFUND`` / ``PURCHASE_RETURN_REFUND``) are
rejected: those are corrected through the return workflow, not here.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.modules.accounting.service import assert_period_open
from app.modules.auth.models import User
from app.modules.pos.models import Payment, Sale
from app.modules.setups.models import CustomerDebt, SupplierDebt
from app.shared.audit.service import record_audit
from app.shared.documents import allocate_document_number

REVERSIBLE_TYPES = frozenset(
    {"SALE_PAYMENT", "CUSTOMER_DEBT_PAYMENT", "SUPPLIER_DEBT_PAYMENT", "STOCK_IN_PAYMENT"}
)


def _q2(value) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


async def reverse_payment(
    session: AsyncSession, payment_id, *, reason: str, actor: User
) -> Payment:
    if not reason or not reason.strip():
        raise ValidationError(
            "A reversal reason is required", field_errors={"reason": "Reason required"}
        )
    reason = reason.strip()

    result = await session.execute(
        select(Payment)
        .where(Payment.id == payment_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    original = result.scalar_one_or_none()
    if original is None:
        raise NotFoundError("Payment not found")

    if original.reversal_of_id is not None:
        raise ConflictError("A reversal entry cannot itself be reversed")
    if original.reversed_at is not None:
        raise ConflictError("This payment has already been reversed")
    if original.payment_type not in REVERSIBLE_TYPES:
        raise ConflictError(
            f"{original.payment_type} is corrected through the return workflow, not a reversal"
        )
    amount = _q2(original.amount)
    if amount <= 0:
        raise ConflictError("Only incoming payments can be reversed")

    await assert_period_open(
        session, on_date=original.created_at, entity="Payment reversal"
    )

    # ------------------------------------------------ restore the balance
    if original.customer_debt_id is not None:
        debt = (
            await session.execute(
                select(CustomerDebt)
                .where(CustomerDebt.id == original.customer_debt_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if debt is None:
            raise NotFoundError("The customer debt behind this payment no longer exists")
        debt.paid_amount = max(Decimal("0.00"), _q2(debt.paid_amount) - amount)
        debt.remaining_amount = _q2(debt.original_amount) - debt.paid_amount
        debt.status = (
            "PAID"
            if debt.remaining_amount <= 0
            else ("PARTIAL" if debt.paid_amount > 0 else "UNPAID")
        )
    elif original.payment_type == "CUSTOMER_DEBT_PAYMENT":
        raise ConflictError("This debt payment is not linked to a customer debt")

    if original.supplier_debt_id is not None:
        supplier_debt = (
            await session.execute(
                select(SupplierDebt)
                .where(SupplierDebt.id == original.supplier_debt_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if supplier_debt is None:
            raise NotFoundError("The supplier debt behind this payment no longer exists")
        supplier_debt.paid_amount = max(
            Decimal("0.00"), _q2(supplier_debt.paid_amount) - amount
        )
        supplier_debt.remaining_amount = (
            _q2(supplier_debt.original_amount) - supplier_debt.paid_amount
        )
        supplier_debt.status = (
            "PAID"
            if supplier_debt.remaining_amount <= 0
            else ("PARTIAL" if supplier_debt.paid_amount > 0 else "UNPAID")
        )
    elif original.payment_type in {"SUPPLIER_DEBT_PAYMENT", "STOCK_IN_PAYMENT"}:
        raise ConflictError("This supplier payment has no debt to restore; correct the purchase through the return workflow")

    if original.sale_id is not None and original.payment_type == "SALE_PAYMENT":
        sale = (
            await session.execute(
                select(Sale).where(Sale.id == original.sale_id).with_for_update()
            )
        ).scalar_one_or_none()
        if sale is None:
            raise NotFoundError("The invoice behind this payment no longer exists")
        sale.paid_amount = max(Decimal("0.00"), _q2(sale.paid_amount) - amount)
        sale.debt_amount = _q2(sale.grand_total) - sale.paid_amount
        sale.payment_status = (
            "PAID"
            if sale.debt_amount <= 0
            else ("PARTIAL" if sale.paid_amount > 0 else "UNPAID")
        )
        # A fully paid invoice had no debt row; reversing its payment makes the
        # customer owe the restored amount again.
        if original.customer_debt_id is None and sale.debt_amount > 0:
            customer_id = original.customer_id or sale.customer_id
            if customer_id is None:
                raise ConflictError(
                    "This walk-in invoice has no customer to carry the restored "
                    "balance; correct it with a sales return instead"
                )
            existing = (
                await session.execute(
                    select(CustomerDebt).where(CustomerDebt.sale_id == sale.id)
                )
            ).scalar_one_or_none()
            if existing is None:
                session.add(
                    CustomerDebt(
                        customer_id=customer_id,
                        sale_id=sale.id,
                        invoice_no=sale.invoice_no,
                        original_amount=sale.grand_total,
                        paid_amount=sale.paid_amount,
                        remaining_amount=sale.debt_amount,
                        due_date=None,
                        status="PARTIAL" if sale.paid_amount > 0 else "UNPAID",
                        currency=sale.currency,
                        exchange_rate=sale.exchange_rate,
                    )
                )
            else:
                existing.paid_amount = sale.paid_amount
                existing.remaining_amount = sale.debt_amount
                existing.status = sale.payment_status

    # ------------------------------------------------ compensating entry
    reversal = Payment(
        payment_no=await allocate_document_number(
            session,
            "SUPPLIER_DEBT_PAYMENT"
            if original.supplier_id is not None
            else "CUSTOMER_DEBT_PAYMENT",
        ),
        sale_id=original.sale_id,
        customer_id=original.customer_id,
        supplier_id=original.supplier_id,
        customer_debt_id=original.customer_debt_id,
        supplier_debt_id=original.supplier_debt_id,
        payment_type=original.payment_type,
        payment_method=original.payment_method,
        amount=-amount,
        currency=original.currency,
        exchange_rate=original.exchange_rate,
        document_currency=original.document_currency,
        tendered_currency=original.tendered_currency,
        tendered_amount=(
            -_q2(original.tendered_amount)
            if original.tendered_amount is not None
            else -amount
        ),
        reference_no=original.reference_no,
        note=f"Reversal of {original.payment_no}: {reason}",
        reversal_of_id=original.id,
        created_by=actor.id,
    )
    session.add(reversal)

    original.reversed_at = datetime.now(timezone.utc)
    original.reversed_by = actor.id
    original.reversal_reason = reason

    await session.flush()
    await record_audit(
        session,
        action="payment_reversed",
        module="payments",
        user_id=actor.id,
        entity_type="payment",
        entity_id=original.id,
        new_values={
            "payment_no": original.payment_no,
            "reversal_no": reversal.payment_no,
            "amount": str(amount),
            "reason": reason,
        },
    )
    await session.commit()
    await session.refresh(reversal)
    return reversal

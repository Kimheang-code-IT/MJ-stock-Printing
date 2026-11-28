"""Database-level financial CHECK constraints (migration 0043).

The service layer already validates business rules; these constraints are the
last line of defense. Critically, they must ACCEPT the reversal model
(negative compensating rows) and REJECT impossible money.
"""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError


async def _violation(session, sql: str) -> bool:
    """True when the statement is rejected by a CHECK/NOT NULL constraint.

    Runs inside a SAVEPOINT so the surrounding transaction stays usable."""
    try:
        async with session.begin_nested():
            await session.execute(text(sql))
    except IntegrityError:
        return True
    return False


@pytest.mark.asyncio
async def test_constraints_accept_valid_money_and_reversals(db_session):

    from sqlalchemy import select

    from app.modules.pos.models import Payment
    rows = (await db_session.execute(select(Payment))).scalars().all()
    # Every existing payment satisfies the rules (ordinary >= 0; reversals signed).
    assert all(
        payment.amount >= 0 or payment.reversal_of_id is not None for payment in rows
    )


@pytest.mark.asyncio
async def test_constraint_rejects_negative_ordinary_payment(db_session):
    assert await _violation(
        db_session,
        "INSERT INTO payments (id, payment_no, payment_type, payment_method, amount, created_by) "
        "VALUES (gen_random_uuid(), 'XTEST-NEG', 'SALE_PAYMENT', 'CASH', -5, "
        "(select id from users limit 1))",
    )


@pytest.mark.asyncio
async def test_constraint_allows_negative_reversal_row(db_session):
    # A compensating reversal row (negative, pointing at an original) is VALID.
    await db_session.execute(
        text(
            "INSERT INTO payments (id, payment_no, payment_type, payment_method, amount, "
            "created_by) VALUES (gen_random_uuid(), 'XTEST-ORIG', 'SALE_PAYMENT', 'CASH', 1, "
            "(select id from users limit 1))"
        )
    )
    await db_session.execute(
        text(
            "INSERT INTO payments (id, payment_no, payment_type, payment_method, amount, "
            "reversal_of_id, created_by) VALUES (gen_random_uuid(), 'XTEST-REV', "
            "'SALE_PAYMENT', 'CASH', -1, (select id from payments where payment_no = "
            "'XTEST-ORIG' limit 1), (select id from users limit 1))"
        )
    )
    await db_session.rollback()


@pytest.mark.asyncio
async def test_constraint_rejects_nonpositive_exchange_rate(db_session):
    assert await _violation(
        db_session,
        "INSERT INTO payments (id, payment_no, payment_type, payment_method, amount, "
        "exchange_rate, created_by) VALUES (gen_random_uuid(), 'XTEST-RATE', 'SALE_PAYMENT', "
        "'CASH', 5, 0, (select id from users limit 1))",
    )


@pytest.mark.asyncio
async def test_constraint_rejects_negative_sale_and_debt(db_session):
    """Deterministic: seeds its OWN sale + debt, so suite order cannot matter."""
    import uuid as _uuid

    customer_id = (
        await db_session.execute(text("SELECT id FROM customers LIMIT 1"))
    ).scalar_one_or_none()
    if customer_id is None:
        pytest.skip("no customer seeded in this test database")

    invoice_no = f"XTEST-{_uuid.uuid4().hex[:8]}"
    sale_id = (
        await db_session.execute(
            text(
                "INSERT INTO sales (id, invoice_no, customer_id, sale_date, subtotal, "
                "delivery_price, grand_total, paid_amount, debt_amount, payment_status, "
                "sale_status, cashier_id) VALUES (gen_random_uuid(), :inv, :cid, now(), "
                "0, 0, 10, 0, 10, 'UNPAID', 'COMPLETED', (SELECT id FROM users LIMIT 1)) "
                "RETURNING id"
            ),
            {"inv": invoice_no, "cid": customer_id},
        )
    ).scalar_one()
    await db_session.execute(
        text(
            "INSERT INTO customer_debts (id, customer_id, sale_id, invoice_no, "
            "original_amount, paid_amount, remaining_amount, status) VALUES "
            "(gen_random_uuid(), :cid, :sid, :inv, 10, 0, 10, 'UNPAID')"
        ),
        {"cid": customer_id, "sid": sale_id, "inv": invoice_no},
    )
    await db_session.commit()

    # Negative money is rejected at the database level.
    assert await _violation(
        db_session, f"UPDATE sales SET grand_total = -1 WHERE invoice_no = '{invoice_no}'"
    )
    assert await _violation(
        db_session,
        f"UPDATE customer_debts SET remaining_amount = -1 WHERE invoice_no = '{invoice_no}'",
    )

    # A statement that matches no row is fine: constraints only fire on
    # changed rows, so the CHECK cannot break unrelated updates.
    assert (
        await _violation(
            db_session,
            "UPDATE customer_debts SET remaining_amount = -1 WHERE id = gen_random_uuid()",
        )
        is False
    )
    await db_session.rollback()


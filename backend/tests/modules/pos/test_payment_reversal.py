"""Safe payment reversal (docs/05 — immutable payments).

The original row is preserved and marked; ONE compensating negative row of
the same type points back via `reversal_of_id`, so Finance → Payments nets to
the truth without a second ledger. Outstanding balances are restored
atomically.
"""

from decimal import Decimal

import pytest
from sqlalchemy import text

from tests.modules.pos.helpers import balance_of, make_customer, make_stocked_product
from tests.utils import admin_headers, create_user_with_role, login


@pytest.fixture(autouse=True)
async def _clean_periods(db_session):
    await db_session.execute(text("DELETE FROM accounting_periods"))
    await db_session.commit()
    yield
    await db_session.execute(text("DELETE FROM accounting_periods"))
    await db_session.commit()


async def _ledger(client, headers) -> list[dict]:
    response = await client.get("/api/v1/reports/payments?limit=200", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["data"]


def _reversible(rows: list[dict], payment_type: str | None = None) -> list[dict]:
    """Positive, not-yet-reversed payment rows (reversal entries excluded)."""
    return [
        row
        for row in rows
        if Decimal(str(row["amount"])) > 0
        and row.get("reversal_of_id") is None
        and row.get("reversed_at") is None
        and (payment_type is None or row.get("payment_type") == payment_type)
    ]


@pytest.mark.asyncio
async def test_reverse_partial_ar_payment_restores_the_debt(client):
    headers = await admin_headers(client)
    customer = await make_customer(client, headers, code="REV-C", name="Reversal Buyer")
    product = await make_stocked_product(client, headers, sku="REV-1", name="Reversal Widget")

    sale = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "customer_id": customer["id"],
            "amount_received": "4.00",
            "items": [{"product_id": product["id"], "quantity": "1", "unit_price": "10.00"}],
        },
        headers=headers,
    )
    assert sale.status_code == 201, sale.text
    invoice_no = sale.json()["data"]["invoice_no"]

    debts = await client.get(f"/api/v1/customers/{customer['id']}/debts", headers=headers)
    debt = [row for row in debts.json()["data"] if Decimal(row["remaining_amount"]) > 0][0]

    # The cashier records 5.00 twice by accident (a duplicate is prevented
    # upstream, so this models a second deliberate erroneous entry).
    erroneous = await client.post(
        f"/api/v1/customers/{customer['id']}/debts/{debt['id']}/payments",
        json={"amount": "5.00", "payment_method": "CASH"},
        headers=headers,
    )
    assert erroneous.status_code == 201, erroneous.text
    payment = erroneous.json()["data"]

    reversed_payment = await client.post(
        f"/api/v1/pos/payments/{payment['id']}/reverse",
        json={"reason": "recorded against the wrong invoice"},
        headers=headers,
    )
    assert reversed_payment.status_code == 201, reversed_payment.text
    reversal = reversed_payment.json()["data"]
    assert Decimal(reversal["amount"]) == Decimal("-5.00")
    assert reversal["reversal_of_id"] == payment["id"]
    assert reversal["payment_type"] == "CUSTOMER_DEBT_PAYMENT"

    debts = await client.get(f"/api/v1/customers/{customer['id']}/debts", headers=headers)
    after = [row for row in debts.json()["data"] if row["id"] == debt["id"]][0]
    assert Decimal(after["remaining_amount"]) == Decimal("6.00")
    assert Decimal(after["paid_amount"]) == Decimal("4.00")

    rows = [row for row in await _ledger(client, headers) if row.get("sale_invoice_no") == invoice_no]
    amounts = sorted(Decimal(str(row["amount"])) for row in rows)
    assert amounts == [Decimal("-5.00"), Decimal("4.00"), Decimal("5.00")], rows
    reversed_row = [row for row in rows if Decimal(str(row["amount"])) == Decimal("-5.00")][0]
    assert reversed_row["reversal_of_id"] == payment["id"]
    # The ORIGINAL row keeps the who/why evidence, untouched in amount.
    original_row = [row for row in rows if row["id"] == payment["id"]][0]
    assert original_row["reversal_reason"] == "recorded against the wrong invoice"
    assert original_row["reversed_at"] is not None


@pytest.mark.asyncio
async def test_reverse_fully_paid_sale_recreates_the_customer_debt(client):
    headers = await admin_headers(client)
    customer = await make_customer(client, headers, code="REV-C2", name="Paid Sale Buyer")
    product = await make_stocked_product(client, headers, sku="REV-2", name="Paid Sale Widget")

    sale = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "customer_id": customer["id"],
            "amount_received": "10.00",
            "items": [{"product_id": product["id"], "quantity": "1", "unit_price": "10.00"}],
        },
        headers=headers,
    )
    assert sale.status_code == 201, sale.text
    data = sale.json()["data"]

    rows = [
        row
        for row in await _ledger(client, headers)
        if row.get("sale_invoice_no") == data["invoice_no"]
    ]
    sale_payment = rows[0]

    reversed_payment = await client.post(
        f"/api/v1/pos/payments/{sale_payment['id']}/reverse",
        json={"reason": "cash was never received"},
        headers=headers,
    )
    assert reversed_payment.status_code == 201, reversed_payment.text

    detail = await client.get(f"/api/v1/pos/sales/{data['id']}", headers=headers)
    assert detail.status_code == 200, detail.text
    body = detail.json()["data"]
    assert Decimal(body["paid_amount"]) == Decimal("0.00")
    assert Decimal(body["debt_amount"]) == Decimal("10.00")
    assert body["payment_status"] == "UNPAID"

    debts = await client.get(f"/api/v1/customers/{customer['id']}/debts", headers=headers)
    restored = [row for row in debts.json()["data"] if row.get("invoice_no") == data["invoice_no"]]
    assert restored and Decimal(restored[0]["remaining_amount"]) == Decimal("10.00")


@pytest.mark.asyncio
async def test_reverse_supplier_ap_payment_restores_ap(client):
    headers = await admin_headers(client)
    supplier = (
        await client.post(
            "/api/v1/suppliers", json={"name": "Reversal Supplier"}, headers=headers
        )
    ).json()["data"]
    product = await make_stocked_product(client, headers, sku="REV-3", name="AP Reversal Widget")
    stock_in = await client.post(
        "/api/v1/stock/in",
        json={
            "supplier_id": supplier["id"],
            "paid_amount": "6.00",
            "payment_method": "CASH",
            "items": [{"product_id": product["id"], "quantity": "5", "unit_cost": "2.00"}],
        },
        headers=headers,
    )
    assert stock_in.status_code == 201, stock_in.text

    debts = await client.get(f"/api/v1/suppliers/{supplier['id']}/debts", headers=headers)
    ap = [row for row in debts.json()["data"] if Decimal(row["remaining_amount"]) > 0][0]
    erroneous = await client.post(
        f"/api/v1/suppliers/{supplier['id']}/debts/{ap['id']}/payments",
        json={"amount": "2.00", "payment_method": "BANK_QR"},
        headers=headers,
    )
    assert erroneous.status_code == 201, erroneous.text
    payment = erroneous.json()["data"]

    reversed_payment = await client.post(
        f"/api/v1/pos/payments/{payment['id']}/reverse",
        json={"reason": "wrong supplier account"},
        headers=headers,
    )
    assert reversed_payment.status_code == 201, reversed_payment.text

    debts = await client.get(f"/api/v1/suppliers/{supplier['id']}/debts", headers=headers)
    after = [row for row in debts.json()["data"] if row["id"] == ap["id"]][0]
    assert Decimal(after["remaining_amount"]) == Decimal("4.00")


@pytest.mark.asyncio
async def test_reversal_guards(client):
    headers = await admin_headers(client)
    customer = await make_customer(client, headers, code="REV-C3", name="Guard Buyer")
    product = await make_stocked_product(client, headers, sku="REV-4", name="Guard Widget")
    sale = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "customer_id": customer["id"],
            "amount_received": "10.00",
            "items": [{"product_id": product["id"], "quantity": "1", "unit_price": "10.00"}],
        },
        headers=headers,
    )
    assert sale.status_code == 201, sale.text
    rows = _reversible(await _ledger(client, headers), "SALE_PAYMENT")
    assert rows, "expected at least one sale payment from the seeded product setup"
    payment = rows[0]

    # A reason is mandatory.
    no_reason = await client.post(
        f"/api/v1/pos/payments/{payment['id']}/reverse", json={"reason": ""}, headers=headers
    )
    assert no_reason.status_code == 422, no_reason.text

    first = await client.post(
        f"/api/v1/pos/payments/{payment['id']}/reverse",
        json={"reason": "duplicate entry"},
        headers=headers,
    )
    assert first.status_code == 201, first.text

    # A second reversal of the same payment is refused.
    second = await client.post(
        f"/api/v1/pos/payments/{payment['id']}/reverse",
        json={"reason": "again"},
        headers=headers,
    )
    assert second.status_code == 409, second.text

    # A reversal row cannot itself be reversed.
    reversal_row = [row for row in await _ledger(client, headers) if Decimal(str(row["amount"])) < 0][0]
    recursive = await client.post(        f"/api/v1/pos/payments/{reversal_row['id']}/reverse",
        json={"reason": "undo the undo"},
        headers=headers,
    )
    assert recursive.status_code == 409, recursive.text


@pytest.mark.asyncio
async def test_reversal_requires_permission(client, db_session):
    headers = await admin_headers(client)
    await make_stocked_product(client, headers, sku="REV-5", name="Perm Widget")
    rows = _reversible(await _ledger(client, headers), "SALE_PAYMENT")
    assert rows, "expected at least one sale payment from the seeded product setup"
    payment = rows[0]

    await create_user_with_role(
        db_session,
        email="rev-clerk@mj-test.dev",
        password="rev-clerk-123",
        role_name="Reversal Clerk",
        permissions=["pos.access", "customer.debt.pay"],
    )
    await db_session.commit()
    clerk = await login(client, "rev-clerk@mj-test.dev", "rev-clerk-123")
    clerk_headers = {"Authorization": f"Bearer {clerk['access_token']}"}

    denied = await client.post(
        f"/api/v1/pos/payments/{payment['id']}/reverse",
        json={"reason": "should be denied"},
        headers=clerk_headers,
    )
    assert denied.status_code == 403, denied.text

    allowed = await client.post(
        f"/api/v1/pos/payments/{payment['id']}/reverse",
        json={"reason": "admin approved correction"},
        headers=headers,
    )
    assert allowed.status_code == 201, allowed.text


@pytest.mark.asyncio
async def test_reversal_refuses_closed_period(client, db_session):
    headers = await admin_headers(client)
    customer = await make_customer(client, headers, code="REV-C5", name="Closed Buyer")
    product = await make_stocked_product(client, headers, sku="REV-6", name="Closed Period Widget")
    sale = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "customer_id": customer["id"],
            "amount_received": "10.00",
            "items": [{"product_id": product["id"], "quantity": "1", "unit_price": "10.00"}],
        },
        headers=headers,
    )
    assert sale.status_code == 201, sale.text
    rows = _reversible(
        [
            row
            for row in await _ledger(client, headers)
            if row.get("sale_invoice_no") == sale.json()["data"]["invoice_no"]
        ],
        "SALE_PAYMENT",
    )
    assert rows, "expected at least one sale payment from the seeded product setup"
    payment = rows[0]

    from datetime import datetime, timedelta

    day = payment["payment_date"][:10]
    start = (datetime.fromisoformat(day) - timedelta(days=1)).date()
    end = (datetime.fromisoformat(day) + timedelta(days=1)).date()
    period = await client.post(
        "/api/v1/admin/accounting-periods",
        json={"period_name": "Rev-Period", "start_date": start.isoformat(), "end_date": end.isoformat()},
        headers=headers,
    )
    assert period.status_code == 201, period.text
    closed = await client.post(
        f"/api/v1/admin/accounting-periods/{period.json()['data']['id']}/close", headers=headers
    )
    assert closed.status_code == 200, closed.text

    refused = await client.post(
        f"/api/v1/pos/payments/{payment['id']}/reverse",
        json={"reason": "period is closed"},
        headers=headers,
    )
    assert refused.status_code == 409, refused.text
    assert "closed accounting period" in str(refused.json()["detail"])


@pytest.mark.asyncio
async def test_reversal_never_touches_stock(client):
    headers = await admin_headers(client)
    customer = await make_customer(client, headers, code="REV-C4", name="Stock Guard")
    product = await make_stocked_product(client, headers, sku="REV-7", name="Stock Guard Widget")
    sale = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "customer_id": customer["id"],
            "amount_received": "2.00",
            "items": [{"product_id": product["id"], "quantity": "1", "unit_price": "10.00"}],
        },
        headers=headers,
    )
    assert sale.status_code == 201, sale.text
    before = await balance_of(client, headers, product["id"])
    rows = [row for row in await _ledger(client, headers) if row.get("sale_invoice_no") == sale.json()["data"]["invoice_no"]]
    await client.post(
        f"/api/v1/pos/payments/{rows[0]['id']}/reverse",
        json={"reason": "wrong tender recorded"},
        headers=headers,
    )
    assert await balance_of(client, headers, product["id"]) == before


@pytest.mark.asyncio
async def test_fully_paid_purchase_payment_cannot_reverse_without_restoring_ap(client):
    headers = await admin_headers(client)
    supplier = (await client.post("/api/v1/suppliers", json={"name": "Paid purchase reversal guard"}, headers=headers)).json()["data"]
    product = await make_stocked_product(client, headers, sku="REV-PAID-PURCHASE", name="Paid receipt guard")
    response = await client.post(
        "/api/v1/stock/in", headers=headers,
        json={"supplier_id": supplier["id"], "paid_amount": "10.00", "payment_method": "CASH",
              "items": [{"product_id": product["id"], "quantity": "5", "unit_cost": "2.00"}]},
    )
    assert response.status_code == 201, response.text
    purchase = response.json()["data"]
    query = {"q": purchase["document_no"], "supplier_id": supplier["id"]}
    before = await client.get("/api/v1/reports/payments", params=query, headers=headers)
    rows = before.json()["data"]
    assert len(rows) == 1 and rows[0]["payment_type"] == "STOCK_IN_PAYMENT"
    balance = await balance_of(client, headers, product["id"])
    reversal = await client.post(
        f"/api/v1/pos/payments/{rows[0]['id']}/reverse", headers=headers,
        json={"reason": "Would leave AP inconsistent"},
    )
    assert reversal.status_code == 409, reversal.text
    after = await client.get("/api/v1/reports/payments", params=query, headers=headers)
    assert after.json()["data"] == rows
    assert await balance_of(client, headers, product["id"]) == balance

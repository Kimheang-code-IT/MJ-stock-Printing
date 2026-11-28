"""Sale edit (PATCH /pos/sales/{id}): reverse stock, reapply lines, recalc debt."""

from decimal import Decimal

import pytest

from tests.modules.pos.helpers import balance_of, make_customer, make_stocked_product
from tests.utils import admin_headers


@pytest.mark.asyncio
async def test_sale_edit_reverses_and_reapplies_stock(client):
    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku="EDIT-1", name="Edit Widget")

    created = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "amount_received": "100.00",
            "items": [{"product_id": product["id"], "quantity": "3"}],
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    sale = created.json()["data"]
    assert await balance_of(client, headers, product["id"]) == Decimal("7.0000")

    edited = await client.patch(
        f"/api/v1/pos/sales/{sale['id']}",
        json={"items": [{"product_id": product["id"], "quantity": "2", "unit_price": "15.00"}]},
        headers=headers,
    )
    assert edited.status_code == 200, edited.text
    updated = edited.json()["data"]
    assert Decimal(updated["subtotal"]) == Decimal("30.00")
    assert Decimal(updated["grand_total"]) == Decimal("30.00")
    # 7 + 3 (reversal) - 2 (new line) = 8
    assert await balance_of(client, headers, product["id"]) == Decimal("8.0000")

    movements = await client.get(
        f"/api/v1/stock/movements?product_id={product['id']}", headers=headers
    )
    types = [row["movement_type"] for row in movements.json()["data"]]
    assert "SALE_RETURN" in types
    assert types.count("SALE") == 2


@pytest.mark.asyncio
async def test_sale_edit_recalculates_customer_debt(client):
    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku="EDIT-2", name="Edit Debt Widget")
    customer = await make_customer(client, headers, code="EDIT-C", name="Edit Buyer")

    created = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CUSTOMER_DEBT",
            "customer_id": customer["id"],
            "amount_received": "0",
            "items": [{"product_id": product["id"], "quantity": "3"}],
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    sale = created.json()["data"]
    assert Decimal(sale["debt_amount"]) == Decimal("30.00")

    edited = await client.patch(
        f"/api/v1/pos/sales/{sale['id']}",
        json={"items": [{"product_id": product["id"], "quantity": "1", "unit_price": "10.00"}]},
        headers=headers,
    )
    assert edited.status_code == 200, edited.text
    updated = edited.json()["data"]
    assert Decimal(updated["grand_total"]) == Decimal("10.00")
    assert Decimal(updated["debt_amount"]) == Decimal("10.00")

    debts = await client.get(f"/api/v1/customers/{customer['id']}/debts", headers=headers)
    assert debts.status_code == 200, debts.text
    debt = debts.json()["data"][0]
    assert Decimal(debt["remaining_amount"]) == Decimal("10.00")


@pytest.mark.asyncio
async def test_sale_edit_rejects_invoice_inside_closed_period(client, db_session):
    """An invoice dated inside a CLOSED period cannot be rewritten even when
    today's period is open (docs/03: closed-period invoices read-only)."""
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import text

    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku="EDIT-3", name="Closed Edit Widget")
    sale_date = (datetime.now(timezone.utc) - timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S")
    created = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "amount_received": "30.00",
            "sale_date": sale_date,
            "items": [{"product_id": product["id"], "quantity": "3"}],
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    sale = created.json()["data"]

    # Clear any periods other modules left behind, then close a window around
    # the invoice's own date (same cleanup contract as the closed-period tests).
    await db_session.execute(text("DELETE FROM accounting_periods"))
    await db_session.commit()
    start = (datetime.now(timezone.utc) - timedelta(days=5)).date()
    end = (datetime.now(timezone.utc) - timedelta(days=1)).date()
    period = await client.post(
        "/api/v1/admin/accounting-periods",
        json={"period_name": "CPL-EDIT", "start_date": start.isoformat(), "end_date": end.isoformat()},
        headers=headers,
    )
    assert period.status_code == 201, period.text
    period_id = period.json()["data"]["id"]
    closed = await client.post(
        f"/api/v1/admin/accounting-periods/{period_id}/close", headers=headers
    )
    assert closed.status_code == 200, closed.text

    try:
        edited = await client.patch(
            f"/api/v1/pos/sales/{sale['id']}",
            json={"items": [{"product_id": product["id"], "quantity": "2"}]},
            headers=headers,
        )
        assert edited.status_code == 409, edited.text
        body = edited.json()
        assert "closed accounting period" in str(body.get("detail", body.get("message", "")))
    finally:
        # Other test modules must not inherit this frozen window.
        await db_session.execute(text("DELETE FROM accounting_periods"))
        await db_session.commit()


@pytest.mark.asyncio
async def test_sale_edit_rejects_total_below_recorded_paid(client):
    """An invoice correction is NOT a money-out event: lowering the total
    below what was recorded as paid is rejected (409) and creates NO refund
    payment — real refunds go through the explicit sales-return workflow."""
    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku="EDIT-4", name="Refund Guard Widget")

    created = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "amount_received": "30.00",
            "items": [{"product_id": product["id"], "quantity": "3"}],
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    sale = created.json()["data"]

    edited = await client.patch(
        f"/api/v1/pos/sales/{sale['id']}",
        json={"items": [{"product_id": product["id"], "quantity": "1", "unit_price": "8.00"}]},
        headers=headers,
    )
    assert edited.status_code == 409, edited.text
    body = edited.json()
    assert "below the recorded paid amount" in str(body.get("detail", body.get("message", "")))

    # The ledger holds exactly the money that moved: one 30.00 SALE_PAYMENT,
    # and no refund row for this sale.
    payments = await client.get("/api/v1/reports/payments?limit=50", headers=headers)
    assert payments.status_code == 200, payments.text
    rows = [
        row for row in payments.json()["data"]
        if row.get("sale_invoice_no") == sale["invoice_no"]
    ]
    assert [row["payment_type"] for row in rows] == ["SALE_PAYMENT"]
    assert Decimal(str(rows[0]["amount"])) == Decimal("30.00")

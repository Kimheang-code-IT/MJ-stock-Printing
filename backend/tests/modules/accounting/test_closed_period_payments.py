"""Closed accounting periods block customer/supplier debt payments (spec §5).

The payment posts in the CURRENT open period even when the original sale or
purchase date is old, so a closed period around today must reject all four
debt-payment flows; reopening restores them. Payment currency/rate snapshots
are asserted on the accepted payment rows.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import text

from tests.modules.pos.helpers import make_customer, make_stocked_product
from tests.utils import admin_headers


@pytest.fixture(autouse=True)
async def _cleanup_closed_periods(db_session):
    """Accounting periods persist across the shared test database; clear the
    period table before and after each test here so windows created by other
    modules cannot overlap-block this module's frozen windows."""
    for statement in (
        "DELETE FROM accounting_periods",
    ):
        await db_session.execute(text(statement))
    await db_session.commit()
    yield
    for statement in (
        "DELETE FROM accounting_periods",
    ):
        await db_session.execute(text(statement))
    await db_session.commit()


async def _close_window_around_today(client, headers, name: str) -> str:
    start = (datetime.now(timezone.utc) - timedelta(days=1)).date()
    start = (datetime.now(timezone.utc) - timedelta(days=1)).date()
    end = (datetime.now(timezone.utc) + timedelta(days=1)).date()
    period = await client.post(
        "/api/v1/admin/accounting-periods",
        json={
            "period_name": f"CPL-{name}",
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
        },
        headers=headers,
    )
    assert period.status_code == 201, period.text
    period_id = period.json()["data"]["id"]
    closed = await client.post(
        f"/api/v1/admin/accounting-periods/{period_id}/close", headers=headers
    )
    assert closed.status_code == 200, closed.text
    return period_id


async def _customer_debt(client, headers) -> tuple[dict, dict]:
    product = await make_stocked_product(
        client, headers, sku="CPL-P1", name="Closed Period Product", qty="10"
    )
    customer = await make_customer(client, headers, code="CPL-C1", name="Closed Period Customer")
    sale = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CUSTOMER_DEBT",
            "customer_id": customer["id"],
            "amount_received": "0.00",
            "items": [{"product_id": product["id"], "quantity": "2"}],
        },
        headers=headers,
    )
    assert sale.status_code == 201, sale.text
    debts = await client.get(f"/api/v1/customers/{customer['id']}/debts", headers=headers)
    return customer, debts.json()["data"][0]


async def _supplier_debt(client, headers) -> tuple[dict, dict, dict]:
    supplier = (
        await client.post(
            "/api/v1/suppliers",
            json={"name": "Closed Period Supplier", "phone": "010000000"},
            headers=headers,
        )
    ).json()["data"]
    product = await make_stocked_product(
        client, headers, sku="CPL-P2", name="Closed Period Purchase", qty="5", unit_cost="4.00"
    )
    stock_in = await client.post(
        "/api/v1/stock/in",
        json={
            "supplier_id": supplier["id"],
            "paid_amount": "0.00",
            "items": [{"product_id": product["id"], "quantity": "5", "unit_cost": "4.00"}],
        },
        headers=headers,
    )
    assert stock_in.status_code == 201, stock_in.text
    debts = await client.get(f"/api/v1/suppliers/{supplier['id']}/debts", headers=headers)
    return supplier, debts.json()["data"][0], stock_in.json()["data"]


@pytest.mark.asyncio
async def test_closed_period_blocks_customer_debt_payments(client):
    headers = await admin_headers(client)
    customer, debt = await _customer_debt(client, headers)
    period_id = await _close_window_around_today(client, headers, "Customer Pay Freeze")

    blocked = await client.post(
        f"/api/v1/customers/{customer['id']}/debts/{debt['id']}/payments",
        json={"amount": "5.00", "payment_method": "CASH"},
        headers=headers,
    )
    assert blocked.status_code == 409, blocked.text
    assert "closed accounting period" in blocked.json()["detail"]["message"].lower()

    blocked_open = await client.post(
        f"/api/v1/customers/{customer['id']}/payments",
        json={"amount": "5.00", "payment_method": "CASH"},
        headers=headers,
    )
    assert blocked_open.status_code == 409, blocked_open.text

    reopen = await client.post(
        f"/api/v1/admin/accounting-periods/{period_id}/reopen", json={"reason": "Resume customer collections"}, headers=headers
    )
    assert reopen.status_code == 200

    accepted = await client.post(
        f"/api/v1/customers/{customer['id']}/debts/{debt['id']}/payments",
        json={"amount": "5.00", "payment_method": "CASH"},
        headers=headers,
    )
    assert accepted.status_code == 201, accepted.text
    payment = accepted.json()["data"]
    # The customer-debt document currency (USD, rate 1) is frozen on the row.
    assert payment["currency"] == "USD"
    assert Decimal(str(payment["exchange_rate"])) == Decimal("1")


@pytest.mark.asyncio
async def test_closed_period_blocks_supplier_debt_payments(client):
    headers = await admin_headers(client)
    supplier, debt, _stock_in = await _supplier_debt(client, headers)
    period_id = await _close_window_around_today(client, headers, "Supplier Pay Freeze")

    blocked = await client.post(
        f"/api/v1/suppliers/{supplier['id']}/debts/{debt['id']}/payments",
        json={"amount": "5.00", "payment_method": "CASH"},
        headers=headers,
    )
    assert blocked.status_code == 409, blocked.text

    blocked_open = await client.post(
        f"/api/v1/suppliers/{supplier['id']}/payments",
        json={"amount": "5.00", "payment_method": "CASH"},
        headers=headers,
    )
    assert blocked_open.status_code == 409, blocked_open.text

    reopen = await client.post(
        f"/api/v1/admin/accounting-periods/{period_id}/reopen", json={"reason": "Resume supplier settlements"}, headers=headers
    )
    assert reopen.status_code == 200

    accepted = await client.post(
        f"/api/v1/suppliers/{supplier['id']}/payments",
        json={"amount": "5.00", "payment_method": "CASH"},
        headers=headers,
    )
    assert accepted.status_code == 201, accepted.text
    payment = accepted.json()["data"][0]
    assert payment["currency"] == "USD"


@pytest.mark.asyncio
async def test_khr_debt_payment_snapshots_currency_and_rate(client):
    headers = await admin_headers(client)
    product = await make_stocked_product(
        client, headers, sku="CPL-KHR", name="KHR Debt Product", qty="10"
    )
    customer = await make_customer(client, headers, code="CPL-C2", name="KHR Debt Customer")
    sale = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CUSTOMER_DEBT",
            "customer_id": customer["id"],
            "amount_received": "0.00",
            "currency": "KHR",
            "exchange_rate": "4100",
            "items": [{"product_id": product["id"], "quantity": "2"}],
        },
        headers=headers,
    )
    assert sale.status_code == 201, sale.text
    debts = await client.get(f"/api/v1/customers/{customer['id']}/debts", headers=headers)
    debt = debts.json()["data"][0]

    payment_response = await client.post(
        f"/api/v1/customers/{customer['id']}/debts/{debt['id']}/payments",
        json={"amount": "1000", "payment_method": "CASH"},
        headers=headers,
    )
    assert payment_response.status_code == 201, payment_response.text
    payment = payment_response.json()["data"]
    assert payment["currency"] == "KHR"
    assert Decimal(str(payment["exchange_rate"])) == Decimal("4100")

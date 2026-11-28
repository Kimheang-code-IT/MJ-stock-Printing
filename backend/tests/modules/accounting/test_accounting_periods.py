"""Accounting periods: CRUD, overlap validation, close/reopen, and the
closed-period posting guard enforced by the financial services."""

from datetime import date, datetime, timedelta, timezone

import pytest

from tests.utils import admin_headers


async def _create_period(client, headers, **overrides) -> tuple[dict, dict]:
    payload = {
        "period_name": overrides.get("period_name", "2026-10 Window"),
        "start_date": overrides.get("start_date", "2026-10-01"),
        "end_date": overrides.get("end_date", "2026-10-05"),
    }
    response = await client.post(
        "/api/v1/admin/accounting-periods", json=payload, headers=headers
    )
    return response, payload


@pytest.mark.asyncio
async def test_period_create_list_close_reopen(client):
    headers = await admin_headers(client)
    response, payload = await _create_period(client, headers, period_name="CY-26")
    assert response.status_code == 201, response.text
    period = response.json()["data"]
    assert period["status"] == "OPEN"
    assert period["start_date"] == payload["start_date"]
    assert period["closed_at"] is None

    listing = (
        await client.get("/api/v1/admin/accounting-periods", headers=headers)
    ).json()
    assert listing["meta"]["total"] >= 1
    assert any(row["id"] == period["id"] for row in listing["data"])

    closed = await client.post(
        f"/api/v1/admin/accounting-periods/{period['id']}/close", headers=headers
    )
    assert closed.status_code == 200, closed.text
    body = closed.json()["data"]
    assert body["status"] == "CLOSED"
    assert body["closed_at"] is not None

    reopen = await client.post(
        f"/api/v1/admin/accounting-periods/{period['id']}/reopen",
        json={"reason": "corrections pending"},
        headers=headers,
    )
    assert reopen.status_code == 200, reopen.text
    assert reopen.json()["data"]["status"] == "OPEN"


@pytest.mark.asyncio
async def test_period_overlaps_are_refused(client):
    headers = await admin_headers(client)
    _first, _payload = await _create_period(
        client, headers, period_name="Overlap-A", start_date="2026-09-01", end_date="2026-09-30"
    )
    conflicting, _payload_b = await _create_period(
        client, headers, period_name="Overlap-B", start_date="2026-09-15", end_date="2026-10-05"
    )
    assert conflicting.status_code == 409

    invalid_range, _ = await _create_period(
        client, headers, period_name="Backwards", start_date="2027-02-01", end_date="2027-01-01"
    )
    assert invalid_range.status_code == 422


@pytest.mark.asyncio
async def test_closed_accounting_period_blocks_sale_and_expense_posting(client):
    """Confirmed financial posting inside a CLOSED period is refused; the same
    posting succeeds again once the period reopens."""
    headers = await admin_headers(client)
    from tests.modules.pos.helpers import make_customer, make_stocked_product

    customer = await make_customer(client, headers, code="APC-C1", name="AP Customer")
    product = await make_stocked_product(
        client, headers, sku="AP-P1", name="AP Product", qty="10", selling_price="5.00",
    )

    start = (datetime.now(timezone.utc) - timedelta(days=2)).date()
    end = (datetime.now(timezone.utc) + timedelta(days=2)).date()
    period = await client.post(
        "/api/v1/admin/accounting-periods",
        json={
            "period_name": "Frozen Guard",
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

    sale = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "customer_id": customer["id"],
            "amount_received": "5.00",
            "items": [{"product_id": product["id"], "quantity": "1"}],
        },
        headers=headers,
    )
    assert sale.status_code == 409, sale.text
    assert "closed accounting period" in sale.json()["detail"]["message"].lower()

    expense = await client.post(
        "/api/v1/reports/finance/expenses",
        json={
            "date": date.today().isoformat(),
            "category": "Rent",
            "amount": "12.50",
            "currency": "USD",
            "exchange_rate": "1",
        },
        headers=headers,
    )
    assert expense.status_code == 409, expense.text

    reopen = await client.post(
        f"/api/v1/admin/accounting-periods/{period_id}/reopen", json={"reason": "Resume operations after review"}, headers=headers
    )
    assert reopen.status_code == 200

    sale_after = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "customer_id": customer["id"],
            "amount_received": "5.00",
            "items": [{"product_id": product["id"], "quantity": "1"}],
        },
        headers=headers,
    )
    assert sale_after.status_code == 201, sale_after.text


@pytest.mark.asyncio
async def test_period_routes_require_authentication(client):
    period = await client.get("/api/v1/admin/accounting-periods")
    assert period.status_code == 401
    created = await client.post(
        "/api/v1/admin/accounting-periods",
        json={"period_name": "No Auth", "start_date": "2026-01-01", "end_date": "2026-01-31"},
    )
    assert created.status_code == 401

"""Purchase SERVICE lines (business decision 2026-11).

A purchase line may be a manual SERVICE row: productId=None with a
description + amount. It joins the document total / AP / tax but creates NO
stock movement and never changes the product balance; it is excluded from
purchase returns.
"""

from decimal import Decimal

import pytest
from sqlalchemy import text

from tests.utils import admin_headers


@pytest.fixture(autouse=True)
async def _clean_periods(db_session):
    """Accounting periods persist across the shared test DB; clear them around
    this module so no other module's frozen window blocks the scenario."""
    await db_session.execute(text("DELETE FROM accounting_periods"))
    await db_session.commit()
    yield
    await db_session.execute(text("DELETE FROM accounting_periods"))
    await db_session.commit()


async def _product(client, headers, sku: str) -> dict:
    import uuid as _uuid

    suffix = _uuid.uuid4().hex[:6]
    category = (
        await client.post(
            "/api/v1/categories",
            json={"code": f"C-{sku}-{suffix}", "name": f"Cat {sku} {suffix}"},
            headers=headers,
        )
    ).json()["data"]
    created = await client.post(
        "/api/v1/products",
        json={"sku": f"{sku}-{suffix}", "name": f"Widget {sku}", "category_id": category["id"], "selling_price": "5.00"},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    return created.json()["data"]


async def _balance(client, headers, product_id) -> Decimal:
    response = await client.get(f"/api/v1/products/{product_id}", headers=headers)
    return Decimal(response.json()["data"]["quantity"])


@pytest.mark.asyncio
async def test_service_line_totals_without_stock_movement(client):
    headers = await admin_headers(client)
    product = await _product(client, headers, "SVC")

    response = await client.post("/api/v1/stock/in", json={
        "items": [
            {"productId": product["id"], "quantity": "2", "unit_cost": "4.00"},
            # Manual SERVICE row: description + amount only.
            {"productId": None, "description": "Installation service", "quantity": "1", "unit_cost": "25.00"},
        ],
        "paidAmount": "33.00",
    }, headers=headers)
    assert response.status_code == 201, response.text
    data = response.json()["data"]

    # Subtotal includes the service amount (8 + 25) — full payment, no AP.
    assert Decimal(str(data["total_amount"])) == Decimal("33.00")
    assert Decimal(str(data["paid_amount"])) == Decimal("33.00")
    assert data.get("debt_created") is not True

    items = data["items"]
    service_row = next(row for row in items if row["product_id"] is None)
    assert service_row["description"] == "Installation service"
    assert Decimal(str(service_row["line_total"])) == Decimal("25.00")

    # The product received exactly its own quantity — the service row moved
    # no stock.
    assert await _balance(client, headers, product["id"]) == Decimal("2")


@pytest.mark.asyncio
async def test_service_line_requires_description(client):
    headers = await admin_headers(client)
    response = await client.post("/api/v1/stock/in", json={
        "items": [{"productId": None, "quantity": "1", "unit_cost": "10.00"}],
        "paidAmount": "10.00",
    }, headers=headers)
    assert response.status_code == 422, response.text

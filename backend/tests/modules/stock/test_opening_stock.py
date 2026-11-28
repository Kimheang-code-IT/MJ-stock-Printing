import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.modules.stock.models import StockMovement
from app.shared.audit.models import AuditLog
from tests.utils import admin_headers, create_user_with_role, login


async def make_product(client, headers, opening="10"):
    code = uuid4().hex[:12]
    category = await client.post("/api/v1/categories", json={"code": code, "name": code}, headers=headers)
    response = await client.post("/api/v1/products", json={
        "name": f"Opening {code}", "category_id": category.json()["data"]["id"],
        "selling_price": "5", "cost_price": "2", "opening_stock": opening,
    }, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["data"]


async def test_opening_create_preserves_other_movements_and_audits_corrections(client, db_session):
    headers = await admin_headers(client)
    product = await make_product(client, headers)
    path = f"/api/v1/products/{product['id']}"
    assert Decimal(product["opening_stock"]) == Decimal(product["quantity"]) == 10
    assert Decimal(product["stock_in_qty"]) == Decimal(product["stock_out_qty"]) == 0
    assert Decimal(product["average_cost"]) == 2
    purchase = await client.post("/api/v1/stock/in", json={"paid_amount": "10", "items": [
        {"product_id": product["id"], "quantity": "5", "unit_cost": "2"},
    ]}, headers=headers)
    assert purchase.status_code == 201, purchase.text
    damage = await client.post("/api/v1/stock/damage", json={"items": [
        {"product_id": product["id"], "quantity": "2", "reason": "Broken"},
    ]}, headers=headers)
    assert damage.status_code == 201, damage.text
    sale = await client.post("/api/v1/pos/sales", json={"payment_method": "CASH", "amount_received": "5",
        "items": [{"product_id": product["id"], "quantity": "1"}]}, headers=headers)
    assert sale.status_code == 201, sale.text
    patched = await client.patch(path, json={"opening_stock": "8"}, headers=headers)
    assert patched.status_code == 200, patched.text
    row = patched.json()["data"]
    assert [Decimal(row[key]) for key in ("opening_stock", "quantity", "stock_in_qty", "stock_out_qty", "damage_qty")] == [8, 10, 5, 1, 2]
    same = await client.patch(path, json={"opening_stock": "8"}, headers=headers)
    assert same.status_code == 200
    count = await db_session.scalar(select(func.count()).select_from(StockMovement).where(
        StockMovement.product_id == UUID(product["id"]), StockMovement.reference_type == "opening_stock"))
    assert count == 2  # initial 10, then -2; no duplicate for a retry
    audits = await db_session.scalar(select(func.count()).select_from(AuditLog).where(
        AuditLog.entity_id == UUID(product["id"]), AuditLog.action == "opening_stock_changed"))
    assert audits == 2
    listing = await client.get(f"/api/v1/products?q={product['name']}", headers=headers)
    assert listing.json()["data"][0]["opening_stock"] == row["opening_stock"]


async def test_concurrent_opening_targets_apply_once(client, db_session):
    headers = await admin_headers(client)
    product = await make_product(client, headers, "0")
    responses = await asyncio.gather(*[
        client.patch(f"/api/v1/products/{product['id']}", json={"opening_stock": "12.3456"}, headers=headers)
        for _ in range(2)
    ])
    assert all(response.status_code == 200 for response in responses), [r.text for r in responses]
    row = (await client.get(f"/api/v1/products/{product['id']}", headers=headers)).json()["data"]
    assert Decimal(row["quantity"]) == Decimal(row["opening_stock"]) == Decimal("12.3456")
    assert await db_session.scalar(select(func.count()).select_from(StockMovement).where(
        StockMovement.product_id == UUID(product["id"]))) == 1


async def test_opening_decrease_insufficient_stock_rolls_back_product_edit(client):
    headers = await admin_headers(client)
    product = await make_product(client, headers)
    damaged = await client.post("/api/v1/stock/damage", json={"items": [
        {"product_id": product["id"], "quantity": "8", "reason": "Broken"},
    ]}, headers=headers)
    assert damaged.status_code == 201
    path = f"/api/v1/products/{product['id']}"
    rejected = await client.patch(path, json={"opening_stock": "0", "name": "Must roll back"}, headers=headers)
    assert rejected.status_code == 409
    row = (await client.get(path, headers=headers)).json()["data"]
    assert row["name"] == product["name"]
    assert Decimal(row["opening_stock"]) == 10
    assert Decimal(row["quantity"]) == 2


@pytest.mark.parametrize("value", ["-1", "NaN", "1.23456", "100000000000000"])
async def test_opening_validates_precision_and_nonnegative(client, value):
    headers = await admin_headers(client)
    product = await make_product(client, headers, "0")
    response = await client.patch(f"/api/v1/products/{product['id']}", json={"opening_stock": value}, headers=headers)
    assert response.status_code == 422, response.text


async def test_opening_requires_stock_adjust_but_unchanged_value_allows_metadata_edit(client, db_session):
    admin = await admin_headers(client)
    product = await make_product(client, admin)
    email = f"opening-{uuid4().hex}@example.com"
    await create_user_with_role(db_session, email=email, password="123456", role_name=email,
        permissions=["product.create", "product.update", "stock.view"])
    await db_session.commit()
    auth = await login(client, email, "123456")
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    path = f"/api/v1/products/{product['id']}"
    denied = await client.patch(path, json={"opening_stock": "11"}, headers=headers)
    assert denied.status_code == 403, denied.text
    allowed = await client.patch(path, json={"opening_stock": "10", "name": "Metadata edit"}, headers=headers)
    assert allowed.status_code == 200, allowed.text
    assert Decimal(allowed.json()["data"]["quantity"]) == 10


async def test_closed_period_blocks_opening_change_only(client):
    headers = await admin_headers(client)
    product = await make_product(client, headers)
    today = datetime.now(timezone.utc).date()
    period = await client.post("/api/v1/admin/accounting-periods", json={
        "period_name": f"Opening {uuid4().hex[:8]}",
        "start_date": str(today - timedelta(days=1)), "end_date": str(today + timedelta(days=1)),
    }, headers=headers)
    assert period.status_code == 201, period.text
    period_id = period.json()["data"]["id"]
    assert (await client.post(f"/api/v1/admin/accounting-periods/{period_id}/close", headers=headers)).status_code == 200
    try:
        path = f"/api/v1/products/{product['id']}"
        assert (await client.patch(path, json={"opening_stock": "12"}, headers=headers)).status_code == 409
        assert (await client.patch(path, json={"opening_stock": "10", "name": "Closed metadata edit"}, headers=headers)).status_code == 200
    finally:
        reopened = await client.post(f"/api/v1/admin/accounting-periods/{period_id}/reopen", json={"reason": "Opening stock test complete"}, headers=headers)
        assert reopened.status_code == 200, reopened.text

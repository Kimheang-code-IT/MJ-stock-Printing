"""POS sale-UOM snapshot: the invoice shows the SELECTED sale unit."""

from decimal import Decimal

import pytest

from tests.utils import admin_headers


async def _uom_id(client, headers, code: str) -> str:
    """Seeded UOM catalog id (`/api/v1/uoms/options`)."""
    response = await client.get("/api/v1/uoms/options", headers=headers)
    assert response.status_code == 200, response.text
    options = {row["code"]: row for row in response.json()["data"]}
    return options[code]["id"]


async def _product(client, headers, *, sku, base_uom_id, price="2.00") -> dict:
    category = (
        await client.post(
            "/api/v1/categories", json={"code": f"C-{sku}", "name": f"Cat {sku}"}, headers=headers
        )
    ).json()["data"]
    product = (
        await client.post(
            "/api/v1/products",
            json={
                "sku": sku,
                "name": f"UOM {sku}",
                "category_id": category["id"],
                "selling_price": price,
                "baseUomId": base_uom_id,
            },
            headers=headers,
        )
    ).json()["data"]
    stock_in = await client.post(
        "/api/v1/stock/in",
        json={
            "paid_amount": "24.00",
            "items": [{"product_id": product["id"], "quantity": "24", "unit_cost": "1.00"}],
        },
        headers=headers,
    )
    assert stock_in.status_code == 201, stock_in.text
    return product


@pytest.mark.asyncio
async def test_sale_line_snapshots_the_selected_uom(client):
    """A line sold in a non-base UOM stores uom_code + uom_factor; quantity
    stays in base units and the receipt carries the display conversion."""
    headers = await admin_headers(client)
    base = await _uom_id(client, headers, "PCS")
    product = await _product(client, headers, sku="UOMSNAP", base_uom_id=base)

    # Sell 1 pack = 12 pcs at $24 per pack ($2 per base unit × factor 12).
    response = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "amount_received": "24.00",
            "items": [{
                "product_id": product["id"],
                "quantity": "12",
                "unit_price": "2.00",
                "uomCode": "PK",
                "uomFactor": "12",
            }],
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    sale = response.json()["data"]
    item = sale["items"][0]
    assert item["uom_code"] == "PK"
    assert Decimal(item["uom_factor"]) == Decimal("12")
    # Line total unchanged by the display conversion.
    assert Decimal(item["line_total"]) == Decimal("24.00")

    receipt = (await client.get(f"/api/v1/pos/sales/{sale['id']}/receipt", headers=headers)).json()["data"]
    receipt_item = receipt["items"][0]
    assert receipt_item["uom_code"] == "PK"
    assert Decimal(receipt_item["uom_factor"]) == Decimal("12")


@pytest.mark.asyncio
async def test_area_line_drops_the_uom_snapshot(client):
    """Sold-by-area lines bill in m² — a sent UOM is ignored."""
    headers = await admin_headers(client)
    base = await _uom_id(client, headers, "PCS")
    product = await _product(client, headers, sku="UOMAREA", base_uom_id=base)

    response = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "amount_received": "20.00",
            "items": [{
                "product_id": product["id"],
                "quantity": "2",
                "height": "2",
                "width": "1",
                "unit_price": "5.00",
                "uomCode": "PK",
                "uomFactor": "12",
            }],
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    item = response.json()["data"]["items"][0]
    assert item["uom_code"] is None
    assert item["uom_factor"] is None


@pytest.mark.asyncio
async def test_service_line_rejects_a_uom(client):
    headers = await admin_headers(client)
    response = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "amount_received": "10.00",
            "items": [{"description": "Framing", "quantity": "1", "unit_price": "10.00", "uomCode": "PK"}],
        },
        headers=headers,
    )
    assert response.status_code == 422, response.text

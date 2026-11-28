"""Checkout / purchase-confirmation idempotency (spec §3.5, §4.3, §7).

A retried POST with the same client key returns the original document
instead of creating a duplicate invoice/payment or double-receiving stock.
Requests without a key behave as before. The sale-return refund beyond an
open debt is recorded as an immutable SALE_RETURN_REFUND payment row.
"""

from decimal import Decimal

import pytest

from tests.modules.pos.helpers import make_customer, make_stocked_product
from tests.utils import admin_headers


@pytest.mark.asyncio
async def test_repeated_checkout_with_same_key_returns_original_sale(client):
    headers = await admin_headers(client)
    product = await make_stocked_product(
        client, headers, sku="IDM-P1", name="Idempotent Widget", qty="10"
    )
    customer = await make_customer(client, headers, code="IDM-C1", name="Idempotent Customer")

    payload = {
        "payment_method": "CASH",
        "customer_id": customer["id"],
        "amount_received": "20.00",
        "idempotency_key": "checkout-key-1",
        "items": [{"product_id": product["id"], "quantity": "2"}],
    }
    first = await client.post("/api/v1/pos/sales", json=payload, headers=headers)
    assert first.status_code == 201, first.text
    second = await client.post("/api/v1/pos/sales", json=payload, headers=headers)
    assert second.status_code == 201, second.text

    assert second.json()["data"]["id"] == first.json()["data"]["id"]
    assert second.json()["data"]["invoice_no"] == first.json()["data"]["invoice_no"]

    listing = (await client.get("/api/v1/pos/sales", headers=headers)).json()
    matches = [row for row in listing["data"] if row["invoice_no"] == first.json()["data"]["invoice_no"]]
    assert len(matches) == 1


@pytest.mark.asyncio
async def test_checkout_without_key_still_creates_two_sales(client):
    headers = await admin_headers(client)
    product = await make_stocked_product(
        client, headers, sku="IDM-P2", name="Keyless Widget", qty="10"
    )
    customer = await make_customer(client, headers, code="IDM-C2", name="Keyless Customer")

    payload = {
        "payment_method": "CASH",
        "customer_id": customer["id"],
        "amount_received": "10.00",
        "items": [{"product_id": product["id"], "quantity": "1"}],
    }
    first = await client.post("/api/v1/pos/sales", json=payload, headers=headers)
    second = await client.post("/api/v1/pos/sales", json=payload, headers=headers)
    assert first.status_code == 201 and second.status_code == 201
    assert first.json()["data"]["id"] != second.json()["data"]["id"]


@pytest.mark.asyncio
async def test_repeated_purchase_confirmation_with_same_key_single_stock_in(client):
    headers = await admin_headers(client)
    category = (
        await client.post(
            "/api/v1/categories", json={"code": "IDM-CAT", "name": "Idem Cat"}, headers=headers
        )
    ).json()["data"]
    product = (
        await client.post(
            "/api/v1/products",
            json={
                "sku": "IDM-P3",
                "name": "Purchase Idem Product",
                "category_id": category["id"],
                "selling_price": "5.00",
            },
            headers=headers,
        )
    ).json()["data"]

    payload = {
        "paid_amount": "20.00",
        "idempotency_key": "purchase-key-1",
        "items": [{"product_id": product["id"], "quantity": "10", "unit_cost": "2.00"}],
    }
    first = await client.post("/api/v1/stock/in", json=payload, headers=headers)
    assert first.status_code == 201, first.text
    second = await client.post("/api/v1/stock/in", json=payload, headers=headers)
    assert second.status_code == 201, second.text

    assert second.json()["data"]["id"] == first.json()["data"]["id"]
    assert second.json()["data"]["document_no"] == first.json()["data"]["document_no"]

    detail = await client.get(f"/api/v1/products/{product['id']}", headers=headers)
    assert Decimal(detail.json()["data"]["quantity"]) == Decimal("10")


@pytest.mark.asyncio
async def test_sale_return_refund_beyond_open_debt_is_recorded(client):
    """A returned fully-paid sale records an immutable SALE_RETURN_REFUND
    payment so the Finance ledger shows the money out."""
    headers = await admin_headers(client)
    product = await make_stocked_product(
        client, headers, sku="IDM-P4", name="Refund Widget", qty="10"
    )
    customer = await make_customer(client, headers, code="IDM-C3", name="Refund Customer")

    sale = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "customer_id": customer["id"],
            "amount_received": "20.00",
            "items": [{"product_id": product["id"], "quantity": "2"}],
        },
        headers=headers,
    )
    assert sale.status_code == 201, sale.text
    sale_id = sale.json()["data"]["id"]
    sale_item_id = sale.json()["data"]["items"][0]["id"]

    returned = await client.post(
        f"/api/v1/pos/sales/{sale_id}/return",
        json={"reason": "damaged", "items": [{"sale_item_id": sale_item_id, "quantity": "2"}]},
        headers=headers,
    )
    assert returned.status_code == 201, returned.text

    payments = (await client.get(f"/api/v1/customers/{customer['id']}/payments", headers=headers)).json()["data"]
    refunds = [row for row in payments if row["payment_type"] == "SALE_RETURN_REFUND"]
    assert len(refunds) == 1
    assert Decimal(str(refunds[0]["amount"])) == Decimal("20.00")
    assert refunds[0]["currency"] == "USD"

"""POS manual SERVICE lines: description + amount, no product/stock (2026-11)."""

from decimal import Decimal

import pytest

from tests.modules.pos.helpers import balance_of, make_stocked_product
from tests.modules.pos.helpers import make_customer
from tests.utils import admin_headers


async def _post_sale(client, headers, *, items, amount="100.00", method="CASH"):
    return await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": method,
            "amount_received": amount,
            "items": items,
        },
        headers=headers,
    )


@pytest.mark.asyncio
async def test_service_line_saves_without_stock_movement(client):
    """A manual service line stores the description, adds its amount to the
    subtotal and leaves every product balance untouched."""
    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku="POS-SVC", name="Service Widget")

    response = await _post_sale(
        client,
        headers,
        items=[
            {"product_id": product["id"], "quantity": "1", "unit_price": "10.00"},
            {"description": "Design layout fee", "quantity": "1", "unit_price": "12.50"},
        ],
    )
    assert response.status_code == 201, response.text
    sale = response.json()["data"]
    assert Decimal(sale["subtotal"]) == Decimal("22.50")

    service_rows = [item for item in sale["items"] if item["product_id"] is None]
    assert len(service_rows) == 1
    assert service_rows[0]["product_name"] == "Design layout fee"
    assert Decimal(service_rows[0]["unit_price"]) == Decimal("12.50")
    assert Decimal(service_rows[0]["line_total"]) == Decimal("12.50")

    # The product's stock only moved for the product line.
    assert await balance_of(client, headers, product["id"]) == Decimal("9")

    # The receipt (print payload) carries the typed description.
    receipt = await client.get(
        f"/api/v1/pos/sales/{sale['id']}/receipt", headers=headers
    )
    assert receipt.status_code == 200, receipt.text
    names = [item["name"] for item in receipt.json()["data"]["items"]]
    assert "Design layout fee" in names


@pytest.mark.asyncio
async def test_service_line_requires_description_and_amount(client):
    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku="POS-SVC2", name="Service Widget 2")

    no_amount = await _post_sale(
        client,
        headers,
        items=[{"description": "Framing service", "quantity": "1"}],
    )
    assert no_amount.status_code == 422, no_amount.text

    neither = await _post_sale(
        client,
        headers,
        items=[{}],
        amount="10.00",
    )
    assert neither.status_code == 422, neither.text


@pytest.mark.asyncio
async def test_sale_edit_can_swap_a_product_line_for_a_service_line(client):
    """Editing replaces product lines with services: the reversed stock comes
    back and the new service adds no movement."""
    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku="POS-SVC3", name="Service Widget 3")

    sale = (
        await _post_sale(
            client,
            headers,
            items=[{"product_id": product["id"], "quantity": "2"}],
            amount="20.00",
        )
    ).json()["data"]

    response = await client.patch(
        f"/api/v1/pos/sales/{sale['id']}",
        json={
            "items": [
                {"product_id": product["id"], "quantity": "1", "unit_price": "10.00"},
                {"description": "Lamination", "quantity": "1", "unit_price": "10.00"},
            ]
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    updated = response.json()["data"]
    assert Decimal(updated["subtotal"]) == Decimal("20.00")
    assert any(item["product_id"] is None for item in updated["items"])
    assert await balance_of(client, headers, product["id"]) == Decimal("9")


@pytest.mark.asyncio
async def test_return_of_a_service_line_never_restocks(client):
    """Returning a manual service line refunds money but never touches stock."""
    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku="POS-SVC4", name="Service Widget 4")
    balance_before = await balance_of(client, headers, product["id"])

    sale = (
        await _post_sale(
            client,
            headers,
            items=[{"description": "Binding", "quantity": "1", "unit_price": "8.00"}],
            amount="8.00",
        )
    ).json()["data"]
    service_item = next(item for item in sale["items"] if item["product_id"] is None)

    response = await client.post(
        f"/api/v1/pos/sales/{sale['id']}/return",
        json={
            "reason": "Service cancelled",
            "items": [{"sale_item_id": service_item["id"], "quantity": "1", "restock": True}],
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    returned = response.json()["data"]
    assert Decimal(returned["refund_amount"]) == Decimal("8.00")
    assert returned["items"][0]["product_id"] is None
    assert returned["items"][0]["restock"] is False
    # Nothing went back to stock: the sale never took anything out.
    assert await balance_of(client, headers, product["id"]) == balance_before


@pytest.mark.asyncio
async def test_optional_charge_flows_to_bank_payment_receipt_and_ar_without_stock(client):
    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku="POS-CHARGE", name="Charge contract")
    customer = await make_customer(client, headers, code="CHARGE-CUSTOMER", name="Charge Customer")
    response = await client.post(
        "/api/v1/pos/sales", headers=headers,
        json={"customer_id": customer["id"], "payment_method": "BANK_QR", "amount_received": "10.00", "exchange_rate": "4000",
              "items": [{"product_id": product["id"], "quantity": "1", "unit_price": "10.00"},
                        {"description": "Additional charge", "quantity": "1", "unit_price": "2.50"}]},
    )
    assert response.status_code == 201, response.text
    sale = response.json()["data"]
    assert Decimal(sale["grand_total"]) == Decimal("12.50")
    assert Decimal(sale["exchange_rate"]) == Decimal("4000")
    assert Decimal(sale["debt_amount"]) == Decimal("2.50")
    charge = next(item for item in sale["items"] if item["product_id"] is None)
    receipt = await client.get(f"/api/v1/pos/sales/{sale['id']}/receipt", headers=headers)
    assert receipt.status_code == 200, receipt.text
    assert Decimal(receipt.json()["data"]["exchange_rate"]) == Decimal("4000")
    assert any(item["name"] == "Additional charge" for item in receipt.json()["data"]["items"])
    payments = await client.get("/api/v1/reports/payments", params={"q": sale["invoice_no"]}, headers=headers)
    assert payments.status_code == 200, payments.text
    assert any(row["payment_method"] == "BANK_QR" and Decimal(row["amount"]) == Decimal("10.00") for row in payments.json()["data"])
    returned = await client.post(
        f"/api/v1/pos/sales/{sale['id']}/return", headers=headers,
        json={"reason": "Waive additional charge", "items": [{"sale_item_id": charge["id"], "quantity": "1", "restock": True}]},
    )
    assert returned.status_code == 201, returned.text
    assert returned.json()["data"]["items"][0]["restock"] is False
    debts = (await client.get(f"/api/v1/customers/{customer['id']}/debts", headers=headers)).json()["data"]
    assert Decimal(debts[0]["remaining_amount"]) == 0
    assert await balance_of(client, headers, product["id"]) == Decimal("9")

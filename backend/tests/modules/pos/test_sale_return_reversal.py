"""Reverse Back a recorded sale return (business decision 2026-11)."""

from decimal import Decimal
from datetime import date, timedelta
import io

import pytest
from openpyxl import load_workbook

from tests.utils import admin_headers
from tests.modules.pos.helpers import make_customer


async def _product(client, headers, *, sku: str) -> dict:
    category = (
        await client.post(
            "/api/v1/categories", json={"code": f"C-{sku}", "name": f"Cat {sku}"}, headers=headers
        )
    ).json()["data"]
    product = (
        await client.post(
            "/api/v1/products",
            json={"sku": sku, "name": f"Reverse {sku}", "category_id": category["id"], "selling_price": "10.00"},
            headers=headers,
        )
    ).json()["data"]
    stock_in = await client.post(
        "/api/v1/stock/in",
        json={"paid_amount": "12.00", "items": [{"product_id": product["id"], "quantity": "6", "unit_cost": "2.00"}]},
        headers=headers,
    )
    assert stock_in.status_code == 201, stock_in.text
    return product


async def _balance(client, headers, product_id) -> Decimal:
    response = await client.get(f"/api/v1/products/{product_id}", headers=headers)
    return Decimal(response.json()["data"]["quantity"])


@pytest.mark.asyncio
async def test_sale_return_reversal_restores_invoice_stock_and_refund(client):
    headers = await admin_headers(client)
    product = await _product(client, headers, sku="SRTR-1")
    assert await _balance(client, headers, product["id"]) == Decimal("6")

    sale = (
        await client.post(
            "/api/v1/pos/sales",
            json={
                "payment_method": "CASH",
                "amount_received": "20.00",
                "items": [{"product_id": product["id"], "quantity": "2"}],
            },
            headers=headers,
        )
    ).json()["data"]
    assert await _balance(client, headers, product["id"]) == Decimal("4")

    returned = (
        await client.post(
            f"/api/v1/pos/sales/{sale['id']}/return",
            json={
                "reason": "Customer changed their mind",
                "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": "2", "restock": True}],
            },
            headers=headers,
        )
    ).json()["data"]
    assert Decimal(returned["refund_amount"]) == Decimal("20.00")
    assert await _balance(client, headers, product["id"]) == Decimal("6")

    response = await client.post(
        f"/api/v1/pos/sale-returns/{returned['id']}/reverse",
        json={"reason": "Return recorded by mistake"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    restored = response.json()["data"]
    assert restored["sale_status"] == "COMPLETED"
    assert Decimal(restored["items"][0]["returned_quantity"]) == Decimal("0")
    # The restock is undone: the goods leave stock again.
    assert await _balance(client, headers, product["id"]) == Decimal("4")

    # The refund payment is reversed with ONE compensating negative entry.
    payments = await client.get("/api/v1/reports/payments?q=SRT", headers=headers)
    assert payments.status_code == 200, payments.text
    ledger = payments.json()["data"]
    refund_rows = [row for row in ledger if row["payment_type"] == "SALE_RETURN_REFUND"]
    reversal_rows = [row for row in ledger if row["payment_type"] == "SALE_RETURN_REFUND" and row.get("reversal_of_id")]
    assert len(refund_rows) >= 1
    assert len(reversal_rows) >= 1
    assert Decimal(reversal_rows[-1]["amount"]) == Decimal("-20.00")


@pytest.mark.asyncio
async def test_sale_return_cannot_be_reversed_twice(client):
    headers = await admin_headers(client)
    product = await _product(client, headers, sku="SRTR-2")
    sale = (
        await client.post(
            "/api/v1/pos/sales",
            json={
                "payment_method": "CASH",
                "amount_received": "10.00",
                "items": [{"product_id": product["id"], "quantity": "1"}],
            },
            headers=headers,
        )
    ).json()["data"]
    returned = (
        await client.post(
            f"/api/v1/pos/sales/{sale['id']}/return",
            json={
                "reason": "Wrong item",
                "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": "1", "restock": True}],
            },
            headers=headers,
        )
    ).json()["data"]

    first = await client.post(
        f"/api/v1/pos/sale-returns/{returned['id']}/reverse",
        json={"reason": "Made by mistake"},
        headers=headers,
    )
    assert first.status_code == 200, first.text

    second = await client.post(
        f"/api/v1/pos/sale-returns/{returned['id']}/reverse",
        json={"reason": "Again"},
        headers=headers,
    )
    assert second.status_code == 409, second.text


@pytest.mark.asyncio
@pytest.mark.parametrize("collected", ["20.00", "40.00"])
async def test_return_reversal_restores_only_debt_credit_not_cash_refund(client, collected):
    headers = await admin_headers(client)
    suffix = collected.split(".")[0]
    product = await _product(client, headers, sku=f"SRTR-MIX-{suffix}")
    customer = await make_customer(client, headers, code=f"SRTR-C-{suffix}", name=f"Return settlement {suffix}")
    response = await client.post(
        "/api/v1/pos/sales",
        json={"payment_method": "CUSTOMER_DEBT", "customer_id": customer["id"],
              "items": [{"product_id": product["id"], "quantity": "4"}]}, headers=headers,
    )
    assert response.status_code == 201, response.text
    sale = response.json()["data"]
    debts_url = f"/api/v1/customers/{customer['id']}/debts"
    debt = (await client.get(debts_url, headers=headers)).json()["data"][0]
    payment = await client.post(
        f"{debts_url}/{debt['id']}/payments",
        json={"amount": collected, "payment_method": "CASH"}, headers=headers,
    )
    assert payment.status_code == 201, payment.text
    owed_before = Decimal("40.00") - Decimal(collected)
    returned = await client.post(
        f"/api/v1/pos/sales/{sale['id']}/return",
        json={"reason": "Mixed debt credit and cash refund",
              "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": "3", "restock": True}]},
        headers=headers,
    )
    assert returned.status_code == 201, returned.text
    document = returned.json()["data"]
    reversal = await client.post(
        f"/api/v1/pos/sale-returns/{document['id']}/reverse",
        json={"reason": "Restore pre-return balance"}, headers=headers,
    )
    assert reversal.status_code == 200, reversal.text
    restored_debt = (await client.get(debts_url, headers=headers)).json()["data"][0]
    assert Decimal(restored_debt["remaining_amount"]) == owed_before
    assert Decimal(restored_debt["paid_amount"]) == Decimal(collected)
    ledger = await client.get(
        "/api/v1/reports/payments", params={"q": document["return_no"]}, headers=headers,
    )
    assert ledger.status_code == 200, ledger.text
    rows = ledger.json()["data"]
    assert len(rows) == 2
    assert sum(Decimal(row["amount"]) for row in rows) == 0
    original = next(row for row in rows if not row["reversal_of_id"])
    compensating = next(row for row in rows if row["reversal_of_id"])
    assert Decimal(original["amount"]) == Decimal("30.00") - min(Decimal("30.00"), owed_before)
    assert compensating["reversal_of_id"] == original["id"]
    assert compensating["tendered_currency"] == original["tendered_currency"]
    assert Decimal(compensating["tendered_amount"]) == -Decimal(original["tendered_amount"])
    exported = await client.post(
        "/api/v1/export/system", headers=headers,
        json={"scope": "customer", "customer_id": customer["id"],
              "start_date": str(date.today() - timedelta(days=2)), "end_date": str(date.today() + timedelta(days=2))},
    )
    assert exported.status_code == 200, exported.text
    workbook = load_workbook(io.BytesIO(exported.content))
    export_row = next(row for row in workbook["Sales Returns"].values if document["return_no"] in row)
    assert "REVERSED" in export_row and "Restore pre-return balance" in export_row
    assert any("Sales Returns" in row and "REVERSED" in str(row) for row in workbook["General Report"].values)

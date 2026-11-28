"""Reverse Back a recorded purchase return (business decision 2026-11)."""

from decimal import Decimal
from datetime import date, timedelta
import io

import pytest
from openpyxl import load_workbook

from tests.modules.stock.test_purchase_return import (
    _balance,
    _make_product,
    _make_supplier,
    _stock_in,
    _supplier_debt,
)
from tests.utils import admin_headers


async def _return(client, headers, stock_in, *, quantity="4") -> dict:
    item_id = stock_in["items"][0]["id"]
    response = await client.post(
        f"/api/v1/stock/in/{stock_in['id']}/return",
        json={
            "reason": "Damaged in shipment",
            "lines": [{"stock_transaction_item_id": item_id, "quantity": quantity}],
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


@pytest.mark.asyncio
async def test_purchase_return_reversal_restores_stock_and_debt(client):
    headers = await admin_headers(client)
    product = await _make_product(client, headers, sku="PRTR-1", name="Reverse Back Widget")
    supplier = await _make_supplier(client, headers, "PRTR-1")
    stock_in = await _stock_in(
        client,
        headers,
        [{"product_id": product["id"], "quantity": "10", "unit_cost": "2.00"}],
        supplier_id=supplier["id"],
        paid="0.00",
    )

    returned = await _return(client, headers, stock_in)
    assert await _balance(client, headers, product["id"]) == Decimal("6.0000")
    debt_after_return = await _supplier_debt(client, headers, supplier["id"])
    assert Decimal(debt_after_return["remaining_amount"]) == Decimal("12.00")

    response = await client.post(
        f"/api/v1/stock/purchase-returns/{returned['id']}/reverse",
        json={"reason": "Return made by mistake"},
        headers=headers,
    )
    assert response.status_code == 200, response.text

    # Stock and the supplier debt are restored to the pre-return state.
    assert await _balance(client, headers, product["id"]) == Decimal("10.0000")
    debt = await _supplier_debt(client, headers, supplier["id"])
    assert Decimal(debt["remaining_amount"]) == Decimal("20.00")
    assert debt["status"] == "UNPAID"


@pytest.mark.asyncio
async def test_purchase_return_cannot_be_reversed_twice(client):
    headers = await admin_headers(client)
    product = await _make_product(client, headers, sku="PRTR-2", name="Double Reverse Widget")
    stock_in = await _stock_in(
        client,
        headers,
        [{"product_id": product["id"], "quantity": "6", "unit_cost": "2.00"}],
        paid="12.00",
    )
    returned = await _return(client, headers, stock_in, quantity="2")

    first = await client.post(
        f"/api/v1/stock/purchase-returns/{returned['id']}/reverse",
        json={"reason": "Made by mistake"},
        headers=headers,
    )
    assert first.status_code == 200, first.text

    second = await client.post(
        f"/api/v1/stock/purchase-returns/{returned['id']}/reverse",
        json={"reason": "Again"},
        headers=headers,
    )
    assert second.status_code == 409, second.text


@pytest.mark.asyncio
async def test_paid_purchase_return_reversal_nets_supplier_credit_in_finance(client):
    headers = await admin_headers(client)
    product = await _make_product(client, headers, sku="PRTR-CREDIT", name="Credit reversal")
    supplier = await _make_supplier(client, headers, "PRTR-CREDIT")
    stock_in = await _stock_in(
        client, headers, [{"product_id": product["id"], "quantity": "10", "unit_cost": "2.00"}],
        supplier_id=supplier["id"], paid="20.00",
    )
    returned = await _return(client, headers, stock_in)
    response = await client.post(
        f"/api/v1/stock/purchase-returns/{returned['id']}/reverse",
        json={"reason": "Undo supplier credit"}, headers=headers,
    )
    assert response.status_code == 200, response.text
    ledger = await client.get(
        "/api/v1/reports/payments", params={"q": returned["return_no"], "supplier_id": supplier["id"]}, headers=headers,
    )
    assert ledger.status_code == 200, ledger.text
    rows = ledger.json()["data"]
    assert len(rows) == 2
    assert all(row["payment_type"] == "SUPPLIER_RETURN_CREDIT" for row in rows)
    assert sum(Decimal(row["amount"]) for row in rows) == 0
    original = next(row for row in rows if not row["reversal_of_id"])
    compensating = next(row for row in rows if row["reversal_of_id"])
    assert Decimal(original["amount"]) == Decimal("8.00")
    assert compensating["reversal_of_id"] == original["id"]
    assert Decimal(compensating["tendered_amount"]) == -Decimal(original["tendered_amount"])
    assert await _balance(client, headers, product["id"]) == Decimal("10")
    exported = await client.post(
        "/api/v1/export/system", headers=headers,
        json={"scope": "supplier", "supplier_id": supplier["id"],
              "start_date": str(date.today() - timedelta(days=2)), "end_date": str(date.today() + timedelta(days=2))},
    )
    assert exported.status_code == 200, exported.text
    workbook = load_workbook(io.BytesIO(exported.content))
    export_row = next(row for row in workbook["Purchase Returns"].values if returned["return_no"] in row)
    assert "REVERSED" in export_row and "Undo supplier credit" in export_row
    assert any("Purchase Returns" in row and "REVERSED" in str(row) for row in workbook["General Report"].values)

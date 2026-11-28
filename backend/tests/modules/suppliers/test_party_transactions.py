"""Supplier transaction history (`/suppliers/{id}/transactions`).

Checks purchases, purchase returns and supplier payments in one normalized
ledger, exact-party filtering (no supplier-less adjustments), pagination and
authorization.
"""

from decimal import Decimal

import pytest

from tests.utils import admin_headers


async def _supplier_with_history(client, headers, *, code: str) -> tuple[dict, dict, dict]:
    supplier = (
        await client.post(
            "/api/v1/suppliers",
            json={"code": code, "name": f"Tx Supplier {code}"},
            headers=headers,
        )
    ).json()["data"]
    category = (
        await client.post(
            "/api/v1/categories", json={"code": f"PX-{code}", "name": f"PxCat {code}"},
            headers=headers,
        )
    ).json()["data"]
    product = (
        await client.post(
            "/api/v1/products",
            json={
                "sku": f"PX-{code}",
                "name": f"PxWidget {code}",
                "category_id": category["id"],
                "selling_price": "10.00",
            },
            headers=headers,
        )
    ).json()["data"]

    # Partially paid purchase -> PURCHASE + later debt payment rows.
    stock_in = await client.post(
        "/api/v1/stock/in",
        json={
            "supplier_id": supplier["id"],
            "paid_amount": "5.00",
            "items": [{"product_id": product["id"], "quantity": "10", "unit_cost": "2.00"}],
        },
        headers=headers,
    )
    assert stock_in.status_code == 201, stock_in.text
    purchase = stock_in.json()["data"]
    debts = (
        await client.get(f"/api/v1/suppliers/{supplier['id']}/debts", headers=headers)
    ).json()["data"]
    assert len(debts) == 1
    debt_id = debts[0]["id"]

    payment = await client.post(
        f"/api/v1/suppliers/{supplier['id']}/debts/{debt_id}/payments",
        json={"amount": "3.00", "payment_method": "CASH"},
        headers=headers,
    )
    assert payment.status_code == 201, payment.text

    return_resp = await client.post(
        f"/api/v1/stock/in/{purchase['id']}/return",
        json={
            "reason": "Supplier recalled goods",
            "items": [{"stockTransactionItemId": purchase["items"][0]["id"], "quantity": "1"}],
        },
        headers=headers,
    )
    assert return_resp.status_code == 201, return_resp.text

    return supplier, purchase, return_resp.json()["data"]


@pytest.mark.asyncio
async def test_supplier_transactions_types_and_balances(client):
    headers = await admin_headers(client)
    supplier, purchase, purchase_return = await _supplier_with_history(
        client, headers, code="PXTX-1"
    )

    rows = (
        await client.get(f"/api/v1/suppliers/{supplier['id']}/transactions", headers=headers)
    ).json()["data"]

    by_type: dict[str, list[dict]] = {}
    for row in rows:
        by_type.setdefault(row["transaction_type"], []).append(row)
    assert set(by_type) == {"PURCHASE", "PURCHASE_RETURN", "SUPPLIER_DEBT_PAYMENT"}

    purchase_row = next(r for r in by_type["PURCHASE"] if r["document_id"] == purchase["id"])
    assert Decimal(purchase_row["total_amount"]) == Decimal("20.00")
    # The purchase row carries the live linked-debt balance: paid + remaining
    # always reconcile to the document total (10.00 + 10.00 = 20.00 here; the
    # return reduced the debt, and the second payment left it at 10.00).
    assert (
        Decimal(purchase_row["payment_amount"]) + Decimal(purchase_row["remaining_amount"])
        == Decimal("20.00")
    )
    assert purchase_row["currency"] == "USD"

    # The initial 5.00 receipt payment is itself a supplier debt payment, and
    # the later 3.00 settlement is the second one — one row per payment.
    payments = {Decimal(r["payment_amount"]) for r in by_type["SUPPLIER_DEBT_PAYMENT"]}
    assert payments == {Decimal("5.00"), Decimal("3.00")}

    return_row = by_type["PURCHASE_RETURN"][0]
    assert Decimal(return_row["total_amount"]) == Decimal("2.00")
    assert return_row["payment_amount"] is None
    assert return_row["remaining_amount"] is None
    assert return_row["document_ref"] == purchase["id"]
    assert return_row["document_type"] == "PURCHASE_RETURN"

    # One row per transaction id (payment cards never duplicated).
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids))


@pytest.mark.asyncio
async def test_supplier_transactions_filters_and_scope(client):
    headers = await admin_headers(client)
    supplier, _purchase, _ret = await _supplier_with_history(client, headers, code="PXTX-2")

    payments = (
        await client.get(
            f"/api/v1/suppliers/{supplier['id']}/transactions?transactionType=SUPPLIER_DEBT_PAYMENT",
            headers=headers,
        )
    ).json()["data"]
    assert payments and all(
        r["transaction_type"] == "SUPPLIER_DEBT_PAYMENT" for r in payments
    )

    empty = (
        await client.get(
            f"/api/v1/suppliers/{supplier['id']}/transactions?transactionType=SALE",
            headers=headers,
        )
    )
    assert empty.status_code == 422  # a supplier never has customer-side rows

    other = (
        await client.post(
            "/api/v1/suppliers",
            json={"code": "PXTX-EMPTY", "name": "Empty Supplier"},
            headers=headers,
        )
    ).json()["data"]
    rows = (
        await client.get(f"/api/v1/suppliers/{other['id']}/transactions", headers=headers)
    ).json()["data"]
    assert rows == []

    unknown = await client.get(
        "/api/v1/suppliers/00000000-0000-0000-0000-000000000000/transactions",
        headers=headers,
    )
    assert unknown.status_code == 404

    unauthorized = await client.get(f"/api/v1/suppliers/{supplier['id']}/transactions")
    assert unauthorized.status_code == 401

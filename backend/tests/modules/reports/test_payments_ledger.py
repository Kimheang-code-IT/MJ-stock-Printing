"""Finance → Payments ledger (GET /reports/payments, spec §5).

One read-only list over the immutable payments table: sale payments,
customer/supplier debt payments, sale-return refunds and supplier-return
credits — each row carrying its frozen tender currency and exchange rate.
"""

from decimal import Decimal

import pytest

from tests.modules.pos.helpers import make_customer, make_stocked_product
from tests.utils import admin_headers


@pytest.mark.asyncio
async def test_payments_ledger_lists_sale_and_debt_tenders(client):
    headers = await admin_headers(client)
    product = await make_stocked_product(
        client, headers, sku="PAY-P1", name="Ledger Widget", qty="10"
    )
    customer = await make_customer(client, headers, code="PAY-C1", name="Ledger Customer")

    # Cash sale (SALE_PAYMENT).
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

    # Debt sale (no payment for the sale itself).
    debt_sale = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CUSTOMER_DEBT",
            "customer_id": customer["id"],
            "amount_received": "0.00",
            "items": [{"product_id": product["id"], "quantity": "1"}],
        },
        headers=headers,
    )
    assert debt_sale.status_code == 201, debt_sale.text
    debts = (await client.get(f"/api/v1/customers/{customer['id']}/debts", headers=headers)).json()["data"]
    debt = next(row for row in debts if Decimal(row["remaining_amount"]) > 0)
    payment = await client.post(
        f"/api/v1/customers/{customer['id']}/debts/{debt['id']}/payments",
        json={"amount": "5.00", "payment_method": "CASH"},
        headers=headers,
    )
    assert payment.status_code == 201, payment.text

    ledger = await client.get("/api/v1/reports/payments", headers=headers)
    assert ledger.status_code == 200, ledger.text
    body = ledger.json()
    assert body["meta"]["total"] >= 1

    by_no = {row["payment_no"]: row for row in body["data"]}
    sale_payment = next(
        (row for row in by_no.values()
         if row["payment_type"] == "SALE_PAYMENT" and row["customer_name"] == "Ledger Customer"),
        None,
    )
    assert sale_payment is not None
    assert Decimal(str(sale_payment["amount"])) == Decimal("20.00")
    assert sale_payment["currency"] == "USD"
    assert sale_payment["sale_invoice_no"] == sale.json()["data"]["invoice_no"]

    debt_payment = next(
        (row for row in by_no.values()
         if row["payment_type"] == "CUSTOMER_DEBT_PAYMENT" and row["customer_name"] == "Ledger Customer"),
        None,
    )
    assert debt_payment is not None
    assert Decimal(str(debt_payment["amount"])) == Decimal("5.00")

    # Filters narrow the ledger correctly.
    filtered = await client.get(
        "/api/v1/reports/payments",
        params={"customer_id": customer["id"], "payment_method": "CASH"},
        headers=headers,
    )
    assert filtered.status_code == 200
    assert all(row["customer_name"] == "Ledger Customer" for row in filtered.json()["data"])


@pytest.mark.asyncio
async def test_payments_ledger_requires_permission(client):
    ledger = await client.get("/api/v1/reports/payments")
    assert ledger.status_code == 401

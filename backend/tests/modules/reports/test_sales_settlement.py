"""Sales Report and invoice receipts follow later AR collections and reversals."""
from decimal import Decimal
from datetime import date, timedelta
import io
import uuid

import pytest
from openpyxl import load_workbook

from tests.modules.pos.helpers import make_customer
from tests.utils import admin_headers


@pytest.mark.asyncio
@pytest.mark.parametrize("party_payment", [False, True])
@pytest.mark.parametrize("currency", ["USD", "KHR"])
async def test_report_and_receipt_follow_collections_and_payment_reversal(client, party_payment, currency):
    headers = await admin_headers(client)
    customer = await make_customer(client, headers, code=f"SET-{uuid.uuid4().hex[:8]}", name="Settled report buyer")
    created = await client.post("/api/v1/pos/sales", headers=headers, json={
        "customer_id": customer["id"], "payment_method": "CASH", "amount_received": "200",
        "currency": currency, "exchange_rate": "4000",
        "items": [{"description": "Job A", "quantity": "1", "unit_price": "1500"},
                  {"description": "Job B", "quantity": "1", "unit_price": "500"}],
    })
    assert created.status_code == 201, created.text
    sale = created.json()["data"]
    debt = (await client.get(f"/api/v1/customers/{customer['id']}/debts", headers=headers)).json()["data"][0]
    path = f"/api/v1/customers/{customer['id']}/payments" if party_payment else f"/api/v1/customers/{customer['id']}/debts/{debt['id']}/payments"

    async def check(paid, remaining, status):
        report = await client.get("/api/v1/reports/sales", params={"q": sale["invoice_no"]}, headers=headers)
        assert report.status_code == 200, report.text
        rows = report.json()["data"]
        assert len(rows) == report.json()["meta"]["total"] == 2
        for row in rows:
            assert Decimal(row["paid_amount"]) == Decimal(paid)
            assert Decimal(row["debt_amount"]) == Decimal(remaining)
            assert row["payment_status"] == status
        receipt = await client.get(f"/api/v1/pos/sales/{sale['id']}/receipt", headers=headers)
        assert receipt.status_code == 200, receipt.text
        assert Decimal(receipt.json()["data"]["paid"]) == Decimal(paid)
        assert Decimal(receipt.json()["data"]["debt_remaining"]) == Decimal(remaining)
        assert receipt.json()["data"]["payment_status"] == status

    await check("200", "1800", "PARTIAL")
    payment = await client.post(path, json={"amount": "1800", "payment_method": "BANK_QR"}, headers=headers)
    assert payment.status_code == 201, payment.text
    await check("2000", "0", "PAID")
    filtered = await client.get("/api/v1/reports/sales", params={"q": sale["invoice_no"], "payment_method": "BANK_QR"}, headers=headers)
    assert filtered.status_code == 200, filtered.text
    assert filtered.json()["meta"]["total"] == 2
    exported = await client.post("/api/v1/export/system", headers=headers, json={
        "scope": "sales", "customer_id": customer["id"],
        "start_date": str(date.today() - timedelta(days=2)), "end_date": str(date.today() + timedelta(days=2)),
    })
    assert exported.status_code == 200, exported.text
    sheet = load_workbook(io.BytesIO(exported.content))["Sales"]
    labels = next(row for row in sheet.values if "Invoice No" in row)
    values = next(row for row in sheet.values if sale["invoice_no"] in row)
    assert values[labels.index("Paid Amount")] == 2000
    assert values[labels.index("Debt Amount")] == 0
    assert values[labels.index("Payment Status")] == "PAID"
    payment_row = payment.json()["data"][0] if party_payment else payment.json()["data"]
    reversed_payment = await client.post(f"/api/v1/pos/payments/{payment_row['id']}/reverse", json={"reason": "Wrong collection"}, headers=headers)
    assert reversed_payment.status_code == 201, reversed_payment.text
    await check("200", "1800", "PARTIAL")


@pytest.mark.asyncio
async def test_return_credit_settles_ar_without_becoming_a_cash_payment(client):
    headers = await admin_headers(client)
    customer = await make_customer(client, headers, code=f"CREDIT-{uuid.uuid4().hex[:8]}", name="Return credit buyer")
    response = await client.post("/api/v1/pos/sales", headers=headers, json={
        "customer_id": customer["id"], "payment_method": "CASH", "amount_received": "200",
        "items": [{"description": "Service", "quantity": "10", "unit_price": "200"}],
    })
    assert response.status_code == 201, response.text
    sale = response.json()["data"]
    returned = await client.post(f"/api/v1/pos/sales/{sale['id']}/return", headers=headers, json={
        "reason": "Cancel nine units", "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": "9", "restock": False}],
    })
    assert returned.status_code == 201, returned.text
    report = await client.get("/api/v1/reports/sales", params={"q": sale["invoice_no"]}, headers=headers)
    row = report.json()["data"][0]
    assert Decimal(row["paid_amount"]) == Decimal("200")
    assert Decimal(row["debt_amount"]) == 0
    assert row["payment_status"] == "PAID"

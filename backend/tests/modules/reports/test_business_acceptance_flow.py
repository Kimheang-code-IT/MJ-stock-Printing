"""End-to-end business acceptance flow (docs/09 §acceptance).

One scenario against the isolated test database:

1. Purchase stock from a supplier (partial supplier payment = split payments).
2. Settle the remaining AP with a second payment (different method).
3. Sell through POS with a partial cash payment (customer debt for the rest).
4. Collect the remaining AR with a second, differently-tendered payment.
5. Process a partial sales return (restock + refund above the open debt).
6. Verify stock, AR/AP, the immutable Finance → Payments ledger and that the
   whole ledger reconciles to the documents (no second payment engine).
7. Close an accounting period around the invoice date and verify the
   historical invoice edit is rejected (documents inside closed periods are
   read-only) while printing/history still works.
"""

from decimal import Decimal

import pytest
from sqlalchemy import text

from tests.modules.pos.helpers import balance_of, make_customer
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


async def _ledger(client, headers, invoice_no: str | None = None) -> list[dict]:
    response = await client.get("/api/v1/reports/payments?limit=100", headers=headers)
    assert response.status_code == 200, response.text
    rows = response.json()["data"]
    if invoice_no is None:
        return rows
    return [row for row in rows if row.get("sale_invoice_no") == invoice_no or row.get("reference_no") == invoice_no]


@pytest.mark.asyncio
async def test_draft_fx_and_reversal_acceptance_flow(client):
    """Second acceptance chain (docs/04 §lifecycle, docs/05 §payment rules):

    1. purchase DRAFT → CONFIRM (final STI number, stock, AP);
    2. settle the AP with a KHR tender on a USD debt (cross-currency);
    3. sell with a single POS tender in the document currency;
    4. record an erroneous AR payment and reverse it (one compensating entry);
    5. the ledger nets out and no stock effect ever came from the draft phase.
    """
    headers = await admin_headers(client)
    supplier = (
        await client.post("/api/v1/suppliers", json={"name": "Draft FX Supplier"}, headers=headers)
    ).json()["data"]
    category = (
        await client.post("/api/v1/categories", json={"code": "ACC2-C", "name": "Draft FX Cat"}, headers=headers)
    ).json()["data"]
    product = (
        await client.post(
            "/api/v1/products",
            json={"sku": "ACC-P2", "name": "Draft FX Widget", "category_id": category["id"], "selling_price": "10.00"},
            headers=headers,
        )
    ).json()["data"]

    # ---------------------------------------------------- 1) draft → confirm
    draft = await client.post(
        "/api/v1/stock/in/drafts",
        json={
            "supplier_id": supplier["id"],
            "paid_amount": "0.00",
            "payment_method": "CASH",
            "items": [{"product_id": product["id"], "quantity": "10", "unit_cost": "2.00"}],
        },
        headers=headers,
    )
    assert draft.status_code == 201, draft.text
    draft_no = draft.json()["data"]["document_no"]
    assert draft_no.startswith("DRAFT-")
    assert await balance_of(client, headers, product["id"]) == Decimal("0.0000")

    confirmed = await client.post(
        f"/api/v1/stock/in/{draft.json()['data']['id']}/confirm",
        json={"paid_amount": "6.00", "payment_method": "CASH"},
        headers=headers,
    )
    assert confirmed.status_code == 200, confirmed.text
    document = confirmed.json()["data"]
    assert document["document_no"].startswith("STI-")
    assert Decimal(document["paid_amount"]) == Decimal("6.00")
    assert await balance_of(client, headers, product["id"]) == Decimal("10.0000")

    # ------------------------------------- 2) settle AP with a KHR tender
    debts = await client.get(f"/api/v1/suppliers/{supplier['id']}/debts", headers=headers)
    ap = [row for row in debts.json()["data"] if Decimal(row["remaining_amount"]) > 0][0]
    assert Decimal(ap["remaining_amount"]) == Decimal("14.00")
    settle = await client.post(
        f"/api/v1/suppliers/{supplier['id']}/debts/{ap['id']}/payments",
        json={"amount": "14", "payment_method": "BANK_QR", "payment_currency": "KHR", "exchange_rate": "4000"},
        headers=headers,
    )
    assert settle.status_code == 201, settle.text
    assert Decimal(settle.json()["data"]["tendered_amount"]) == Decimal("56000.00")

    # ---------------------------- 3) POS sale (single tender, document currency)
    customer = await make_customer(client, headers, code="ACC-CUST2", name="Draft FX Buyer")
    sale = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "customer_id": customer["id"],
            "amount_received": "2.00",
            "items": [{"product_id": product["id"], "quantity": "3", "unit_price": "10.00"}],
        },
        headers=headers,
    )
    assert sale.status_code == 201, sale.text
    sale_row = sale.json()["data"]
    assert Decimal(sale_row["paid_amount"]) == Decimal("2.00")
    assert Decimal(sale_row["debt_amount"]) == Decimal("28.00")

    # ------------------------- 4) erroneous AR payment → safe reversal
    customer_debts = await client.get(f"/api/v1/customers/{customer['id']}/debts", headers=headers)
    ar = [row for row in customer_debts.json()["data"] if Decimal(row["remaining_amount"]) > 0][0]
    erroneous = await client.post(
        f"/api/v1/customers/{customer['id']}/debts/{ar['id']}/payments",
        json={"amount": "5.00", "payment_method": "CASH"},
        headers=headers,
    )
    assert erroneous.status_code == 201, erroneous.text
    payment = erroneous.json()["data"]

    reversed_payment = await client.post(
        f"/api/v1/pos/payments/{payment['id']}/reverse",
        json={"reason": "recorded against the wrong customer"},
        headers=headers,
    )
    assert reversed_payment.status_code == 201, reversed_payment.text
    assert Decimal(reversed_payment.json()["data"]["amount"]) == Decimal("-5.00")

    customer_debts = await client.get(f"/api/v1/customers/{customer['id']}/debts", headers=headers)
    ar_after = [row for row in customer_debts.json()["data"] if row["id"] == ar["id"]][0]
    assert Decimal(ar_after["remaining_amount"]) == Decimal("28.00"), "the erroneous payment is undone"

    # ---------------------------------------- 5) the ledger nets to the truth
    rows = await _ledger(client, headers, document["document_no"])
    supplier_amounts = {(row["payment_type"], Decimal(str(row["amount"]))) for row in rows}
    assert ("SUPPLIER_DEBT_PAYMENT", Decimal("6.00")) in supplier_amounts
    # Cross-currency AP settlement recorded both views.
    ap_rows = [
        row for row in await _ledger(client, headers)
        if row["payment_type"] == "SUPPLIER_DEBT_PAYMENT" and row.get("supplier_name") == "Draft FX Supplier"
    ]
    assert ap_rows, rows
    assert any(Decimal(str(row["tendered_amount"])) == Decimal("56000.00") for row in ap_rows), ap_rows

    sale_rows = [
        row for row in await _ledger(client, headers)
        if row.get("sale_invoice_no") == sale_row["invoice_no"]
    ]
    amounts = sorted(Decimal(str(row["amount"])) for row in sale_rows)
    assert amounts == [Decimal("-5.00"), Decimal("2.00"), Decimal("5.00")], sale_rows
    # Every row keeps the frozen tender snapshot.
    assert all(row.get("document_currency") in ("USD", "KHR") for row in await _ledger(client, headers))


@pytest.mark.asyncio
async def test_full_business_flow_purchase_sale_return_periods(client):
    headers = await admin_headers(client)

    # ---------------------------------------------------------------- supplier
    supplier = (
        await client.post(
            "/api/v1/suppliers",
            json={"name": "Acceptance Supplier", "phone": "077000111"},
            headers=headers,
        )
    ).json()["data"]

    # ---------------------------------------------------- 1) purchase (stock in)
    category = (
        await client.post(
            "/api/v1/categories", json={"code": "ACC-C", "name": "Acceptance Cat"}, headers=headers
        )
    ).json()["data"]
    product = (
        await client.post(
            "/api/v1/products",
            json={
                "sku": "ACC-P1",
                "name": "Acceptance Widget",
                "category_id": category["id"],
                "selling_price": "10.00",
            },
            headers=headers,
        )
    ).json()["data"]
    # 10 units × 2.00 = 20.00; pay 5.00 now → 15.00 AP.
    stock_in = await client.post(
        "/api/v1/stock/in",
        json={
            "supplier_id": supplier["id"],
            "payment_method": "CASH",
            "paid_amount": "5.00",
            "items": [{"product_id": product["id"], "quantity": "10", "unit_cost": "2.00"}],
        },
        headers=headers,
    )
    assert stock_in.status_code == 201, stock_in.text
    assert await balance_of(client, headers, product["id"]) == Decimal("10.0000")

    # AP: 15.00 outstanding.
    debts = await client.get(f"/api/v1/suppliers/{supplier['id']}/debts", headers=headers)
    assert debts.status_code == 200, debts.text
    ap_rows = [row for row in debts.json()["data"] if Decimal(row["remaining_amount"]) > 0]
    assert ap_rows, debts.text
    ap = ap_rows[0]
    assert Decimal(ap["remaining_amount"]) == Decimal("15.00")

    # --------------------------------------- 2) settle AP: second split payment
    ap_payment = await client.post(
        f"/api/v1/suppliers/{supplier['id']}/debts/{ap['id']}/payments",
        json={"amount": "15.00", "payment_method": "BANK_QR", "reference_no": "BANK-1"},
        headers=headers,
    )
    assert ap_payment.status_code == 201, ap_payment.text
    debts = await client.get(f"/api/v1/suppliers/{supplier['id']}/debts", headers=headers)
    assert all(Decimal(row["remaining_amount"]) == 0 for row in debts.json()["data"]), debts.text

    # ------------------------------------------------------------ 3) POS sale
    customer = await make_customer(client, headers, code="ACC-CUST", name="Acceptance Buyer")
    # 3 units × 10 = 30.00; pay 10.00 cash now → 20.00 customer debt (AR).
    sale = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "customer_id": customer["id"],
            "amount_received": "10.00",
            "items": [{"product_id": product["id"], "quantity": "3", "unit_price": "10.00"}],
        },
        headers=headers,
    )
    assert sale.status_code == 201, sale.text
    sale_row = sale.json()["data"]
    assert Decimal(sale_row["grand_total"]) == Decimal("30.00")
    assert Decimal(sale_row["debt_amount"]) == Decimal("20.00")
    assert await balance_of(client, headers, product["id"]) == Decimal("7.0000")

    # --------------------------------------- 4) collect AR: second split payment
    customer_debts = await client.get(f"/api/v1/customers/{customer['id']}/debts", headers=headers)
    assert customer_debts.status_code == 200, customer_debts.text
    ar = [row for row in customer_debts.json()["data"] if Decimal(row["remaining_amount"]) > 0][0]
    collect = await client.post(
        f"/api/v1/customers/{customer['id']}/debts/{ar['id']}/payments",
        json={"amount": "15.00", "payment_method": "BANK_QR", "reference_no": "COLLECT-1"},
        headers=headers,
    )
    assert collect.status_code == 201, collect.text
    customer_debts = await client.get(f"/api/v1/customers/{customer['id']}/debts", headers=headers)
    ar_after = [row for row in customer_debts.json()["data"] if row["id"] == ar["id"]][0]
    assert Decimal(ar_after["remaining_amount"]) == Decimal("5.00")

    # ------------------------------------------- 5) partial return (1 unit, restock)
    sale_detail = await client.get(f"/api/v1/pos/sales/{sale_row['id']}", headers=headers)
    assert sale_detail.status_code == 200, sale_detail.text
    sale_item = sale_detail.json()["data"]["items"][0]
    sale_return = await client.post(
        f"/api/v1/pos/sales/{sale_row['id']}/return",
        json={
            "reason": "customer returned one unit",
            "items": [{"sale_item_id": sale_item["id"], "quantity": "1", "restock": True}],
        },
        headers=headers,
    )
    assert sale_return.status_code == 201, sale_return.text
    returned = sale_return.json()["data"]
    # Refund 10.00: the open AR debt absorbs 5.00, the remaining 5.00 is cash out.
    assert Decimal(returned["refund_amount"]) == Decimal("10.00")
    assert returned["items"][0]["restock"] is True
    # 7 returned + 1 restocked − 0 = 8
    assert await balance_of(client, headers, product["id"]) == Decimal("8.0000")

    customer_debts = await client.get(f"/api/v1/customers/{customer['id']}/debts", headers=headers)
    ar_after = [row for row in customer_debts.json()["data"] if row["id"] == ar["id"]][0]
    assert Decimal(ar_after["remaining_amount"]) == Decimal("0.00"), "return clears the open AR"

    # --------------------------------------------- 6) immutable payments ledger
    rows = await _ledger(client, headers)
    assert len(rows) >= 5
    # Split supplier payments: CASH 5.00 + BANK_QR 15.00 (no duplicate engine rows).
    supplier_rows = [row for row in rows if row.get("supplier_name") == "Acceptance Supplier"]
    assert {(row["payment_method"], Decimal(str(row["amount"]))) for row in supplier_rows} == {
        ("CASH", Decimal("5.00")),
        ("BANK_QR", Decimal("15.00")),
    }
    # Split customer payments for the invoice: CASH 10.00 + BANK_QR 15.00 + refund 5.00.
    invoice_rows = [row for row in rows if row.get("sale_invoice_no") == sale_row["invoice_no"]]
    methods = [(row["payment_type"], row["payment_method"], Decimal(str(row["amount"]))) for row in invoice_rows]
    assert ("SALE_PAYMENT", "CASH", Decimal("10.00")) in methods
    assert ("CUSTOMER_DEBT_PAYMENT", "BANK_QR", Decimal("15.00")) in methods
    assert ("SALE_RETURN_REFUND", "CASH", Decimal("5.00")) in methods
    # Currency snapshots recorded on every row.
    assert all(row.get("currency") in ("USD", "KHR") for row in rows)

    # --------------------------------------- 7) closed-period historical invoice
    sale_detail = await client.get(f"/api/v1/pos/sales/{sale_row['id']}", headers=headers)
    sale_day = sale_detail.json()["data"]["sale_date"][:10]
    from datetime import datetime, timedelta

    start = (datetime.fromisoformat(sale_day).date() - timedelta(days=1))
    end = (datetime.fromisoformat(sale_day).date() + timedelta(days=1))
    period = await client.post(
        "/api/v1/admin/accounting-periods",
        json={"period_name": "ACC-Period", "start_date": start.isoformat(), "end_date": end.isoformat()},
        headers=headers,
    )
    assert period.status_code == 201, period.text
    period_id = period.json()["data"]["id"]
    closed = await client.post(f"/api/v1/admin/accounting-periods/{period_id}/close", headers=headers)
    assert closed.status_code == 200, closed.text

    # Editing the invoice inside the closed period is rejected…
    edited = await client.patch(
        f"/api/v1/pos/sales/{sale_row['id']}",
        json={"items": [{"product_id": product["id"], "quantity": "1", "unit_price": "9.00"}]},
        headers=headers,
    )
    assert edited.status_code == 409, edited.text

    # …but history and printing stay available.
    receipt = await client.get(f"/api/v1/pos/sales/{sale_row['id']}/receipt", headers=headers)
    assert receipt.status_code == 200, receipt.text
    assert receipt.json()["data"]["invoice_no"] == sale_row["invoice_no"]
    detail = await client.get(f"/api/v1/pos/sales/{sale_row['id']}", headers=headers)
    assert detail.status_code == 200, detail.text

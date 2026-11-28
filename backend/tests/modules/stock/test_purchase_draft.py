"""Purchase draft lifecycle (docs/04 — DRAFT → CONFIRMED / CANCELLED).

A DRAFT has no stock movement, no payment row and no supplier debt. The final
STI document number is allocated only at confirmation; a repeated confirmation
returns the original document (idempotent, no double stock).
"""

from decimal import Decimal

import uuid

import pytest
from sqlalchemy import text

from tests.utils import admin_headers


async def make_product(client, headers, *, sku: str, name: str) -> dict:
    import uuid as _uuid

    suffix = _uuid.uuid4().hex[:6]
    category = (
        await client.post(
            "/api/v1/categories",
            json={"code": f"C-{sku}-{suffix}", "name": f"Cat {sku} {suffix}"},
            headers=headers,
        )
    ).json()["data"]
    created = await client.post(
        "/api/v1/products",
        json={
            "sku": f"{sku}-{suffix}",
            "name": name,
            "category_id": category["id"],
            "selling_price": "10.00",
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    return created.json()["data"]


async def balance_of(client, headers, product_id) -> Decimal:
    response = await client.get(f"/api/v1/products/{product_id}", headers=headers)
    return Decimal(response.json()["data"]["quantity"])


async def test_area_piece_draft_confirmation_does_not_multiply_twice(client):
    headers = await admin_headers(client)
    product = await make_product(client, headers, sku='AREA-DRAFT', name='Area draft')
    created = await client.post('/api/v1/stock/in/drafts', headers=headers, json={
        'paid_amount': '120', 'items': [{'product_id': product['id'], 'quantity': '2',
            'height': '2', 'width': '3', 'unit_cost': '10'}],
    })
    assert created.status_code == 201, created.text
    draft = created.json()['data']
    assert Decimal(draft['items'][0]['quantity']) == Decimal('12')
    assert Decimal(draft['items'][0]['pieces']) == Decimal('2')
    assert await balance_of(client, headers, product['id']) == 0
    for _ in range(2):
        confirmed = await client.post(f"/api/v1/stock/in/{draft['id']}/confirm", headers=headers, json={})
        assert confirmed.status_code == 200, confirmed.text
        assert Decimal(confirmed.json()['data']['total_amount']) == Decimal('120')
        assert await balance_of(client, headers, product['id']) == Decimal('12')


@pytest.fixture(autouse=True)
async def _clean_periods(db_session):
    """Accounting periods persist across the shared test DB; clear them around
    this module so no other module's frozen window blocks the scenario."""
    await db_session.execute(text("DELETE FROM accounting_periods"))
    await db_session.commit()
    yield
    await db_session.execute(text("DELETE FROM accounting_periods"))
    await db_session.commit()


@pytest.mark.asyncio
async def test_draft_has_no_stock_financial_or_numbering_effect(client):
    headers = await admin_headers(client)
    supplier = (
        await client.post(
            "/api/v1/suppliers",
            json={"name": f"Draft Supplier {uuid.uuid4().hex[:6]}"},
            headers=headers,
        )
    ).json()["data"]
    product = await make_product(client, headers, sku="DRAFT-1", name="Draft Widget")

    created = await client.post(
        "/api/v1/stock/in/drafts",
        json={
            "supplier_id": supplier["id"],
            "paid_amount": "4.00",
            "payment_method": "CASH",
            "items": [{"product_id": product["id"], "quantity": "5", "unit_cost": "2.00"}],
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    draft = created.json()["data"]
    assert draft["status"] == "DRAFT"
    assert draft["document_no"].startswith("DRAFT-")
    assert Decimal(draft["total_amount"]) == Decimal("10.00")
    # No money moves while it is a draft.
    assert Decimal(draft["paid_amount"]) == Decimal("0.00")

    # No stock movement and no AP.
    assert await balance_of(client, headers, product["id"]) == Decimal("0.0000")
    debts = await client.get(f"/api/v1/suppliers/{supplier['id']}/debts", headers=headers)
    assert debts.status_code == 200, debts.text
    assert [row for row in debts.json()["data"] if Decimal(row["remaining_amount"]) > 0] == []

    ledger = await client.get("/api/v1/reports/payments?limit=200", headers=headers)
    rows = ledger.json()["data"]
    assert [row for row in rows if row.get("reference_no") == draft["document_no"]] == [], rows
    return draft, supplier, product, headers


@pytest.mark.asyncio
async def test_draft_edit_replace_lines_and_confirm_once(client):
    draft, supplier, product, headers = await test_draft_has_no_stock_financial_or_numbering_effect(
        client
    )
    product2 = await make_product(client, headers, sku="DRAFT-2", name="Draft Widget 2")

    # Edit the draft: 3 × 2.00 of product 2, still 4.00 paid intent.
    edited = await client.patch(
        f"/api/v1/stock/in/{draft['id']}/draft",
        json={
            "supplier_id": supplier["id"],
            "paid_amount": "4.00",
            "payment_method": "CASH",
            "items": [{"product_id": product2["id"], "quantity": "3", "unit_cost": "2.00"}],
        },
        headers=headers,
    )
    assert edited.status_code == 200, edited.text
    updated = edited.json()["data"]
    assert updated["status"] == "DRAFT"
    assert [item["product_id"] for item in updated["items"]] == [product2["id"]]
    assert Decimal(updated["total_amount"]) == Decimal("6.00")

    # Confirm once: real number, stock in, AP for the unpaid balance, payment.
    confirmed = await client.post(
        f"/api/v1/stock/in/{draft['id']}/confirm",
        json={"paid_amount": "4.00", "payment_method": "CASH"},
        headers=headers,
    )
    assert confirmed.status_code == 200, confirmed.text
    document = confirmed.json()["data"]
    assert document["status"] == "CONFIRMED"
    assert document["document_no"].startswith("STI-")
    assert Decimal(document["paid_amount"]) == Decimal("4.00")
    assert await balance_of(client, headers, product2["id"]) == Decimal("3.0000")

    debts = await client.get(f"/api/v1/suppliers/{supplier['id']}/debts", headers=headers)
    ap = [row for row in debts.json()["data"] if Decimal(row["remaining_amount"]) > 0]
    assert len(ap) == 1, debts.text
    assert Decimal(ap[0]["remaining_amount"]) == Decimal("2.00")

    ledger = (
        await client.get("/api/v1/reports/payments?limit=100", headers=headers)
    ).json()["data"]
    supplier_rows = [row for row in ledger if row.get("supplier_name") == supplier["name"]]
    assert len(supplier_rows) == 1, ledger
    assert Decimal(str(supplier_rows[0]["amount"])) == Decimal("4.00")
    assert supplier_rows[0]["document_currency"] == "USD"

    # A repeated confirmation is idempotent: same document, no double stock.
    again = await client.post(
        f"/api/v1/stock/in/{draft['id']}/confirm", json={}, headers=headers
    )
    assert again.status_code == 200, again.text
    assert again.json()["data"]["id"] == document["id"]
    assert again.json()["data"]["document_no"] == document["document_no"]
    assert await balance_of(client, headers, product2["id"]) == Decimal("3.0000")

    # The confirmed purchase cannot be cancelled or re-edited as a draft.
    cancelled = await client.post(
        f"/api/v1/stock/in/{draft['id']}/cancel",
        json={"reason": "should not work"},
        headers=headers,
    )
    assert cancelled.status_code == 409, cancelled.text
    re_edit = await client.patch(
        f"/api/v1/stock/in/{draft['id']}/draft",
        json={"items": [{"product_id": product2["id"], "quantity": "1", "unit_cost": "2.00"}]},
        headers=headers,
    )
    assert re_edit.status_code == 409, re_edit.text


@pytest.mark.asyncio
async def test_cancel_draft_records_reason_and_never_posts(client):
    draft, _supplier, product, headers = await test_draft_has_no_stock_financial_or_numbering_effect(
        client
    )
    cancelled = await client.post(
        f"/api/v1/stock/in/{draft['id']}/cancel",
        json={"reason": "ordered too much"},
        headers=headers,
    )
    assert cancelled.status_code == 200, cancelled.text
    body = cancelled.json()["data"]
    assert body["status"] == "CANCELLED"
    assert body["cancel_reason"] == "ordered too much"
    assert await balance_of(client, headers, product["id"]) == Decimal("0.0000")

    # Cancelling twice / confirming a cancelled draft is refused.
    twice = await client.post(
        f"/api/v1/stock/in/{draft['id']}/cancel", json={"reason": "again"}, headers=headers
    )
    assert twice.status_code == 409, twice.text
    confirm = await client.post(
        f"/api/v1/stock/in/{draft['id']}/confirm", json={}, headers=headers
    )
    assert confirm.status_code == 409, confirm.text

    empty_reason = await client.post(
        f"/api/v1/stock/in/{draft['id']}/cancel", json={"reason": "  "}, headers=headers
    )
    assert empty_reason.status_code in (409, 422), empty_reason.text


@pytest.mark.asyncio
async def test_simultaneous_confirmation_posts_stock_exactly_once(client):
    """Two racing confirmations of the same DRAFT: the row lock serializes
    them, so stock is received once and both callers see the same document."""
    import asyncio

    draft, _supplier, _product, headers = await test_draft_has_no_stock_financial_or_numbering_effect(
        client
    )
    draft_id = draft["id"]
    product_id = draft["items"][0]["product_id"]

    first, second = await asyncio.gather(
        client.post(f"/api/v1/stock/in/{draft_id}/confirm", json={}, headers=headers),
        client.post(f"/api/v1/stock/in/{draft_id}/confirm", json={}, headers=headers),
    )
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    # Exactly one document number, one stock receipt (5 units), one payment.
    assert first.json()["data"]["id"] == second.json()["data"]["id"]
    assert first.json()["data"]["document_no"] == second.json()["data"]["document_no"]
    assert await balance_of(client, headers, product_id) == Decimal("5.0000")

    ledger = (await client.get("/api/v1/reports/payments?limit=200", headers=headers)).json()["data"]
    rows = [
        row for row in ledger
        if row.get("reference_no") == first.json()["data"]["document_no"]
    ]
    assert len(rows) == 1, ledger
    assert Decimal(str(rows[0]["amount"])) == Decimal("4.00")


@pytest.mark.asyncio
async def test_confirm_draft_refuses_closed_period(client):
    draft, _supplier, _product, headers = await test_draft_has_no_stock_financial_or_numbering_effect(
        client
    )
    from datetime import datetime, timedelta, timezone

    start = (datetime.now(timezone.utc) - timedelta(days=1)).date()
    end = (datetime.now(timezone.utc) + timedelta(days=1)).date()
    period = await client.post(
        "/api/v1/admin/accounting-periods",
        json={"period_name": "Draft-Period", "start_date": start.isoformat(), "end_date": end.isoformat()},
        headers=headers,
    )
    assert period.status_code == 201, period.text
    closed = await client.post(
        f"/api/v1/admin/accounting-periods/{period.json()['data']['id']}/close",
        headers=headers,
    )
    assert closed.status_code == 200, closed.text

    confirmed = await client.post(
        f"/api/v1/stock/in/{draft['id']}/confirm", json={}, headers=headers
    )
    assert confirmed.status_code == 409, confirmed.text
    assert "closed accounting period" in str(confirmed.json()["detail"])

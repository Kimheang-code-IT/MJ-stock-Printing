"""Party transaction history (`/customers/{id}/transactions`).

Focused checks: correct transaction types + amounts, exact-party filtering,
payment de-duplication, filters/sort/pagination contract and authorization.
"""

from decimal import Decimal

import pytest

from tests.modules.pos.helpers import make_customer, make_stocked_product
from tests.utils import admin_headers, create_user_with_role, login

HISTORY_EMAIL = "party-viewer@example.com"
HISTORY_PASSWORD = "partyview1"


async def _login_headers(client, db_session, *, email: str, role_name: str, permissions: list[str]):
    await create_user_with_role(
        db_session, email=email, password=HISTORY_PASSWORD,
        role_name=role_name, permissions=permissions,
    )
    await db_session.commit()
    data = await login(client, email, HISTORY_PASSWORD)
    return {"Authorization": f"Bearer {data['access_token']}"}


@pytest.mark.asyncio
async def test_customer_transactions_cover_sale_return_and_payments(client):
    headers = await admin_headers(client)
    customer = await make_customer(client, headers, code="CUS-TX", name="Tx Customer")
    product = await make_stocked_product(
        client, headers, sku="TXP-1", name="Tx Product", qty="20", unit_cost="2.00",
        selling_price="5.00",
    )

    # 1) fully paid sale -> one SALE row with balances
    paid_sale = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "customer_id": customer["id"],
            "amount_received": "10.00",
            "items": [{"product_id": product["id"], "quantity": "2"}],
        },
        headers=headers,
    )
    assert paid_sale.status_code == 201, paid_sale.text
    paid_sale_id = paid_sale.json()["data"]["id"]

    # 2) debt sale -> debt payment row links the customer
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
    debts = (
        await client.get(f"/api/v1/customers/{customer['id']}/debts", headers=headers)
    ).json()["data"]
    assert len(debts) == 1
    debt_id = debts[0]["id"]

    payment = await client.post(
        f"/api/v1/customers/{customer['id']}/debts/{debt_id}/payments",
        json={"amount": "2.00", "payment_method": "CASH"},
        headers=headers,
    )
    assert payment.status_code == 201, payment.text

    # 3) sale return against the fully-paid sale (restock)
    sale_detail = (
        await client.get(f"/api/v1/pos/sales/{paid_sale_id}", headers=headers)
    ).json()["data"]
    sale_items = sale_detail["items"]
    return_response = await client.post(
        f"/api/v1/pos/sales/{paid_sale_id}/return",
        json={
            "reason": "Damaged on delivery",
            "items": [{"sale_item_id": sale_items[0]["id"], "quantity": "1", "restock": True}],
        },
        headers=headers,
    )
    assert return_response.status_code == 201, return_response.text

    rows = (
        await client.get(f"/api/v1/customers/{customer['id']}/transactions", headers=headers)
    ).json()["data"]
    by_type: dict[str, list[dict]] = {}
    for row in rows:
        by_type.setdefault(row["transaction_type"], []).append(row)

    assert set(by_type) == {"SALE", "SALE_RETURN", "SALE_PAYMENT", "CUSTOMER_DEBT_PAYMENT"}

    sale_row = next(r for r in by_type["SALE"] if r["document_id"] == paid_sale_id)
    assert Decimal(sale_row["total_amount"]) == Decimal("10.00")
    assert Decimal(sale_row["payment_amount"]) == Decimal("10.00")
    assert Decimal(sale_row["remaining_amount"]) == Decimal("0.00")
    assert sale_row["document_type"] == "SALE"
    assert sale_row["currency"] == "USD"

    payment_row = by_type["CUSTOMER_DEBT_PAYMENT"][0]
    assert Decimal(payment_row["payment_amount"]) == Decimal("2.00")
    assert Decimal(payment_row["remaining_amount"]) == Decimal("3.00")
    assert payment_row["total_amount"] is None

    return_row = by_type["SALE_RETURN"][0]
    assert Decimal(return_row["total_amount"]) == Decimal("5.00")
    assert return_row["payment_amount"] is None
    assert return_row["document_type"] == "SALE_RETURN"

    debt_sale_row = next(r for r in by_type["SALE"] if r["document_id"] == debt_sale.json()["data"]["id"])
    assert Decimal(debt_sale_row["remaining_amount"]) == Decimal("5.00")

    # Each payment appears exactly once even when it references a sale + debt.
    payment_ids = [r["id"] for r in rows]
    assert len(payment_ids) == len(set(payment_ids))


@pytest.mark.asyncio
async def test_customer_transactions_filters_sort_pagination(client):
    headers = await admin_headers(client)
    customer = await make_customer(client, headers, code="CUS-FIL", name="Filter Customer")
    product = await make_stocked_product(
        client, headers, sku="FILP-1", name="Filter Product", qty="10", selling_price="5.00",
    )
    for _ in range(3):
        sale = await client.post(
            "/api/v1/pos/sales",
            json={
                "payment_method": "CASH",
                "customer_id": customer["id"],
                "amount_received": "5.00",
                "items": [{"product_id": product["id"], "quantity": "1"}],
            },
            headers=headers,
        )
        assert sale.status_code == 201, sale.text

    data = (
        await client.get(
            f"/api/v1/customers/{customer['id']}/transactions?limit=2&page=1", headers=headers
        )
    ).json()
    assert len(data["data"]) == 2
    # 3 sales + their 3 CASH payments = 6 normalized transactions.
    assert data["meta"]["total"] == 6
    assert data["meta"]["limit"] == 2
    assert data["meta"]["page"] == 1
    # Stable newest-first ordering: later created rows come first.
    assert (
        str(data["data"][0]["transaction_date"]) >= str(data["data"][1]["transaction_date"])
    )

    # Type + currency + search filters
    filtered = (
        await client.get(
            f"/api/v1/customers/{customer['id']}/transactions"
            "?transactionType=SALE_PAYMENT&currency=USD",
            headers=headers,
        )
    ).json()["data"]
    assert len(filtered) == 3
    assert all(r["transaction_type"] == "SALE_PAYMENT" for r in filtered)

    unknown_type = await client.get(
        f"/api/v1/customers/{customer['id']}/transactions?transactionType=PURCHASE",
        headers=headers,
    )
    assert unknown_type.status_code == 422

    empty_type = (
        await client.get(
            f"/api/v1/customers/{customer['id']}/transactions?transactionType=SALE_RETURN",
            headers=headers,
        )
    ).json()["data"]
    assert empty_type == []


@pytest.mark.asyncio
async def test_customer_transactions_is_party_scoped(client):
    headers = await admin_headers(client)
    other = await make_customer(client, headers, code="CUS-SCOPE2", name="Scope Other")
    product = await make_stocked_product(
        client, headers, sku="SCPP-1", name="Scope Product", qty="10", selling_price="5.00",
    )
    sale = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "customer_id": other["id"],
            "amount_received": "5.00",
            "items": [{"product_id": product["id"], "quantity": "1"}],
        },
        headers=headers,
    )
    assert sale.status_code == 201

    customer = await make_customer(client, headers, code="CUS-SCOPE", name="Scope Customer")
    rows = (
        await client.get(f"/api/v1/customers/{customer['id']}/transactions", headers=headers)
    ).json()["data"]
    assert rows == []

    unknown = await client.get(
        "/api/v1/customers/00000000-0000-0000-0000-000000000000/transactions",
        headers=headers,
    )
    assert unknown.status_code == 404

    unauthorized = await client.get(
        f"/api/v1/customers/{customer['id']}/transactions",
    )
    assert unauthorized.status_code == 401


@pytest.mark.asyncio
async def test_customer_transactions_requires_view_permission(client, db_session):
    """A user with no customer module permissions is refused with 403."""
    viewer = await _login_headers(
        client, db_session, email=HISTORY_EMAIL, role_name="Party Tx Viewer",
        permissions=["uom.view"],
    )
    response = await client.get(
        "/api/v1/customers/00000000-0000-0000-0000-000000000000/transactions",
        headers=viewer,
    )
    assert response.status_code == 403

"""Settings maintenance actions: clear transactions vs full data reset.

These tests intentionally run destructive endpoints. They create their own
master data first and assert the exact scope of each action:

- clear-transactions deletes sale/purchase/finance rows but keeps inventory
  movements, stock balances and all master data.
- reset-data clears every business table while keeping users, roles,
  permissions, settings, document sequences and local backups.
"""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.modules.accounting.models import AccountingPeriod
from app.modules.auth.models import Role, User
from app.modules.pos.models import Payment, Sale, SaleReturn
from app.modules.reports.models import Expense
from app.modules.setups.models import (
    Brand,
    Category,
    Customer,
    CustomerDebt,
    Supplier,
    SupplierDebt,
    UnitOfMeasure,
)
from app.modules.stock.models import (
    Product,
    PurchaseReturn,
    StockMovement,
    StockTransaction,
)
from app.shared.audit.models import AuditLog
from tests.utils import admin_headers


def maintenance_payload(reset=False):
    return {'confirmation': 'RESET_BUSINESS_DATA' if reset else 'CLEAR_TRANSACTIONS', 'request_id': str(uuid4())}


@pytest.fixture
def recovery_ready(monkeypatch):
    async def verified(session):
        return {'backup_id': 'scope-test-backup.dump', 'restore_verified': True}
    monkeypatch.setattr('app.modules.administration.maintenance.create_verified_recovery', verified)


async def _count(session, model) -> int:
    return int(await session.scalar(select(func.count()).select_from(model)) or 0)


async def _audit_count(session, action: str) -> int:
    return int(
        await session.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.action == action)
        )
        or 0
    )


async def _make_product(client, headers, *, opening: str = "10") -> dict:
    suffix = uuid4().hex[:8]
    category = await client.post(
        "/api/v1/categories",
        json={"code": f"DM-{suffix}", "name": f"Maintenance {suffix}"},
        headers=headers,
    )
    assert category.status_code == 201, category.text
    product = await client.post(
        "/api/v1/products",
        json={
            "name": f"Maintenance Product {suffix}",
            "category_id": category.json()["data"]["id"],
            "selling_price": "10.00",
            "cost_price": "2.00",
            "opening_stock": opening,
        },
        headers=headers,
    )
    assert product.status_code == 201, product.text
    return product.json()["data"]


async def _make_supplier(client, headers) -> dict:
    response = await client.post(
        "/api/v1/suppliers", json={"name": f"Maintenance Supplier {uuid4().hex[:6]}"}, headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


async def _make_customer(client, headers) -> dict:
    suffix = uuid4().hex[:6]
    response = await client.post(
        "/api/v1/customers",
        json={"code": f"DMC-{suffix}", "name": f"Maintenance Buyer {suffix}"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


async def _seed_activity(client, headers) -> dict:
    """Opening stock + purchase + cash sale + debt sale + expense."""
    product = await _make_product(client, headers)
    supplier = await _make_supplier(client, headers)
    customer = await _make_customer(client, headers)

    purchase = await client.post(
        "/api/v1/stock/in",
        json={
            "supplier_id": supplier["id"],
            "paid_amount": "4.00",
            "items": [{"product_id": product["id"], "quantity": "5", "unit_cost": "2.00"}],
        },
        headers=headers,
    )
    assert purchase.status_code == 201, purchase.text

    cash_sale = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "amount_received": "100.00",
            "items": [{"product_id": product["id"], "quantity": "1"}],
        },
        headers=headers,
    )
    assert cash_sale.status_code == 201, cash_sale.text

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

    expense = await client.post(
        "/api/v1/reports/finance/expenses",
        json={
            "date": date.today().isoformat(),
            "category": "Maintenance",
            "description": "Maintenance expense",
            "amount": "25.00",
            "payment_method": "CASH",
        },
        headers=headers,
    )
    assert expense.status_code == 201, expense.text
    return {"product": product, "supplier": supplier, "customer": customer}


@pytest.mark.asyncio
async def test_clear_transactions_keeps_inventory_and_master_data(client, db_session, recovery_ready):
    headers = await admin_headers(client)
    seeded = await _seed_activity(client, headers)
    product = seeded["product"]

    before = (await client.get(f"/api/v1/products/{product['id']}", headers=headers)).json()["data"]
    assert Decimal(before["quantity"]) == Decimal("13")  # 10 opening + 5 purchase - 2 sold
    assert Decimal(before["stock_in_qty"]) == Decimal("5")
    assert Decimal(before["stock_out_qty"]) == Decimal("2")

    response = await client.post("/api/v1/settings/clear-transactions", json=maintenance_payload(), headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["cleared"] is True

    # Every sale/purchase/finance row is gone.
    for model in (
        Sale,
        SaleReturn,
        PurchaseReturn,
        Payment,
        CustomerDebt,
        SupplierDebt,
        Expense,
    ):
        assert await _count(db_session, model) == 0, model.__name__
    assert await db_session.scalar(select(func.count()).select_from(StockTransaction).where(StockTransaction.transaction_type == 'STOCK_IN')) == 0

    # Inventory movements, balances and master data are kept.
    after = (await client.get(f"/api/v1/products/{product['id']}", headers=headers)).json()["data"]
    assert Decimal(after["quantity"]) == Decimal("13")
    assert Decimal(after["opening_stock"]) == Decimal("10")
    assert Decimal(after["stock_in_qty"]) == Decimal("5")
    assert Decimal(after["stock_out_qty"]) == Decimal("2")
    assert await _count(db_session, StockMovement) > 0
    assert await _count(db_session, Product) > 0
    assert await _count(db_session, Customer) > 0
    assert await _count(db_session, Supplier) > 0
    assert await _count(db_session, User) > 0
    assert (await client.get("/api/v1/settings/app-config", headers=headers)).status_code == 200
    assert await _audit_count(db_session, "clear_transactions") >= 1


@pytest.mark.asyncio
async def test_reset_all_data_keeps_users_roles_settings_and_backups(client, db_session, recovery_ready):
    headers = await admin_headers(client)
    await _seed_activity(client, headers)
    assert await _count(db_session, Product) > 0
    audit_before = await _count(db_session, AuditLog)
    sequences_before = (await client.get('/api/v1/admin/document-sequences', headers=headers)).json()['data']
    invoice_before = next(row['next_number'] for row in sequences_before if row['document_type'] == 'INVOICE')

    response = await client.post("/api/v1/settings/reset-data", json=maintenance_payload(True), headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()["data"]
    assert body["cleared"] is True
    assert body["requiresReauth"] is False

    # All business data is gone.
    for model in (
        Product,
        Category,
        Brand,
        Supplier,
        StockMovement,
        StockTransaction,
        PurchaseReturn,
        Sale,
        SaleReturn,
        Payment,
        CustomerDebt,
        SupplierDebt,
        Expense,
        AccountingPeriod,
    ):
        assert await _count(db_session, model) == 0, model.__name__

    # Only the bootstrap Walk-in Customer remains.
    customers = (await client.get("/api/v1/customers", headers=headers)).json()["data"]
    assert len(customers) == 1
    assert customers[0]["is_walk_in"] is True

    # Default UOM catalog is restored so product entry still works.
    assert await _count(db_session, UnitOfMeasure) > 0

    # Administration data is kept.
    assert await _count(db_session, User) > 0
    assert await _count(db_session, Role) > 0
    sequences = (await client.get("/api/v1/admin/document-sequences", headers=headers)).json()["data"]
    assert sequences
    invoice = next(row for row in sequences if row["document_type"] == "INVOICE")
    assert invoice["next_number"] == invoice_before

    # Administration/audit history is kept, and the reset is recorded once.
    assert await _count(db_session, AuditLog) == audit_before + 1
    assert await _audit_count(db_session, "reset_business_data") >= 1

    # The administrator session and settings still work.
    assert (await client.get("/api/v1/auth/me", headers=headers)).status_code == 200
    assert (await client.get("/api/v1/settings/app-config", headers=headers)).status_code == 200

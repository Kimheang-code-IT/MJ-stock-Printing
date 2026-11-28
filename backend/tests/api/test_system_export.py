"""Real PostgreSQL export boundaries, scopes, permissions and workbook semantics."""
import asyncio
import io
import uuid
import zipfile
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from openpyxl import load_workbook
from sqlalchemy import select, func

from app.modules.accounting.models import AccountingPeriod
from app.modules.auth.models import User
from app.modules.pos.models import Sale, SaleItem
from app.modules.setups.models import Customer
from app.shared.export.render import render_xlsx
from app.shared.export.letterhead import Letterhead
from tests.utils import admin_headers, create_user_with_role, login


def cells(sheet):
    return [cell.value for row in sheet for cell in row if cell.value is not None]


@pytest.mark.asyncio
async def test_period_export_is_complete_scoped_and_read_only(client, db_session, monkeypatch):
    headers = await admin_headers(client)
    actor = (await db_session.execute(select(User).where(User.email == "admin@gmail.com"))).scalar_one()
    suffix = uuid.uuid4().hex[:8]
    customer = Customer(code=f"EX-{suffix}", name=f"=Unsafe-{suffix}")
    other = Customer(code=f"OT-{suffix}", name=f"Other-{suffix}")
    period = AccountingPeriod(period_name=f"Export-{suffix}", start_date=date(2025, 4, 1), end_date=date(2025, 4, 30), status="CLOSED")
    db_session.add_all([customer, other, period])
    await db_session.flush()
    # Cambodia April starts March 31 17:00 UTC, ending April 30 17:00 UTC.
    fixtures = [
        ("before", customer, "2025-03-31T16:59:59+00:00"),
        ("start", customer, "2025-03-31T17:00:00+00:00"),
        ("end", customer, "2025-04-30T16:59:59+00:00"),
        ("after", customer, "2025-04-30T17:00:00+00:00"),
        ("other", other, "2025-04-15T00:00:00+00:00"),
    ]
    for label, party, stamp in fixtures:
        sale = Sale(invoice_no=f"EX-{suffix}-{label}", customer_id=party.id,
                    sale_date=datetime.fromisoformat(stamp), subtotal=Decimal("12.34"), grand_total=Decimal("12.34"),
                    paid_amount=0, debt_amount=Decimal("12.34"), currency="USD", exchange_rate=Decimal("4100"),
                    payment_status="UNPAID", cashier_id=actor.id)
        db_session.add(sale)
        await db_session.flush()
        db_session.add(SaleItem(sale_id=sale.id, product_id=None, product_name=f"Service-{suffix}", quantity=1,
                                unit_price=Decimal("12.34"), unit_cost=0, line_total=Decimal("12.34")))
    await db_session.commit()
    count_statement = select(func.count()).select_from(Sale).where(Sale.invoice_no.startswith(f"EX-{suffix}-"))
    count_before = (await db_session.execute(count_statement)).scalar_one()
    payload = {"scope": "customer", "customer_id": str(customer.id), "period_id": str(period.id)}
    responses = await asyncio.gather(*[client.post("/api/v1/export/system", json=payload, headers=headers) for _ in range(2)])
    for response in responses:
        assert response.status_code == 200, response.text
        workbook = load_workbook(io.BytesIO(response.content))
        assert workbook.sheetnames == ["General Report", "Sales", "Sale Lines", "Sales Returns", "Receivables", "Payments"]
        values = cells(workbook["Sales"])
        assert f"EX-{suffix}-start" in values and f"EX-{suffix}-end" in values
        assert f"EX-{suffix}-before" not in values and f"EX-{suffix}-after" not in values
        assert f"EX-{suffix}-other" not in values
        name_cells = [cell for row in workbook["Sales"] for cell in row if cell.value == customer.name]
        assert name_cells and all(cell.data_type == "s" for cell in name_cells)
        assert workbook["Sales"].freeze_panes and workbook["Sales"].auto_filter.ref
        assert workbook["Sales"].print_title_rows.startswith("$1:")
        identity_cells = [cell for cell in workbook["Sales"][1] if isinstance(cell.value, str)]
        assert identity_cells and all(cell.alignment.horizontal == "center" for cell in identity_cells)
        assert workbook["Sales"]._images
        assert any(isinstance(value, (float, int)) and value == 12.34 for value in values)
    count_after = (await db_session.execute(count_statement)).scalar_one()
    assert count_before == count_after
    # Whole-system report queries every dataset, including empty sections.
    response = await client.post("/api/v1/export/system", json={"period_id": str(period.id)}, headers=headers)
    assert response.status_code == 200, response.text
    assert len(load_workbook(io.BytesIO(response.content)).sheetnames) == 19
    # PDFs are a one-click A4 bundle and include the selected period.
    response = await client.post("/api/v1/export/system", json={**payload, "format": "pdf"}, headers=headers)
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert len(archive.namelist()) == 6
        assert all(archive.read(name).startswith(b"%PDF") for name in archive.namelist())
    import app.modules.reports.export_service as exports
    monkeypatch.setattr(exports, "MAX_ROWS", 1)
    response = await client.post("/api/v1/export/system", json=payload, headers=headers)
    assert response.status_code in (400, 422)
    assert "shorter period" in response.text


@pytest.mark.asyncio
async def test_party_history_allows_full_history_without_dates(client, db_session):
    headers = await admin_headers(client)
    actor = (await db_session.execute(select(User).where(User.email == "admin@gmail.com"))).scalar_one()
    suffix = uuid.uuid4().hex[:8]
    customer = Customer(code=f"ALL-{suffix}", name=f"Full-History-{suffix}")
    db_session.add(customer)
    await db_session.flush()
    sale = Sale(invoice_no=f"ALL-{suffix}-1", customer_id=customer.id,
                sale_date=datetime(2024, 1, 15, tzinfo=timezone.utc), subtotal=Decimal("5"), grand_total=Decimal("5"),
                paid_amount=Decimal("5"), debt_amount=0, currency="USD", exchange_rate=Decimal("4100"),
                payment_status="PAID", cashier_id=actor.id)
    db_session.add(sale)
    await db_session.commit()
    payload = {"scope": "customer", "customer_id": str(customer.id)}
    response = await client.post("/api/v1/export/system", json=payload, headers=headers)
    assert response.status_code == 200, response.text
    workbook = load_workbook(io.BytesIO(response.content))
    assert f"ALL-{suffix}-1" in cells(workbook["Sales"])
    assert "All dates" in cells(workbook["General Report"]) or "All dates" in " ".join(
        str(cell.value) for row in workbook["Sales"] for cell in row)
    # Non-party exports still require a period or explicit dates.
    for invalid in ({"scope": "sales"}, {"scope": "all"}):
        denied = await client.post("/api/v1/export/system", json=invalid, headers=headers)
        assert denied.status_code in (400, 422), denied.text


@pytest.mark.asyncio
async def test_export_validates_period_and_filters(client):
    headers = await admin_headers(client)
    for payload in (
        {},
        {"start_date": "2025-04-02", "end_date": "2025-04-01"},
        {"period_id": str(uuid.uuid4())},
        {"scope": "customer", "start_date": "2025-04-01", "end_date": "2025-04-30"},
        {"scope": "all", "customer_id": str(uuid.uuid4()), "start_date": "2025-04-01", "end_date": "2025-04-30"},
        {"period_id": str(uuid.uuid4()), "start_date": "2025-04-01", "end_date": "2025-04-30"},
    ):
        response = await client.post("/api/v1/export/system", json=payload, headers=headers)
        assert response.status_code in (400, 404, 422), response.text
    response = await client.post("/api/v1/export/system", json={})
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_export_enforces_each_dataset_permission(client, db_session):
    suffix = uuid.uuid4().hex[:8]
    email = f"export-{suffix}@test.com"
    await create_user_with_role(db_session, email=email, password="secret123", role_name=f"Export-{suffix}", permissions=["report.sales"])
    await db_session.commit()
    tokens = await login(client, email, "secret123")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    payload = {"start_date": "2025-04-01", "end_date": "2025-04-30"}
    allowed = await client.post("/api/v1/export/system", json={**payload, "scope": "sales"}, headers=headers)
    assert allowed.status_code == 200, allowed.text
    for scope in ("all", "purchases", "payments", "receivables", "inventory"):
        denied = await client.post("/api/v1/export/system", json={**payload, "scope": scope}, headers=headers)
        assert denied.status_code == 403, denied.text


def test_xlsx_letterhead_types_formulas_and_mixed_currency():
    columns = [{"key": "description", "label": "Description"}, {"key": "currency", "label": "Currency"},
               {"key": "amount", "label": "Amount", "type": "money"}]
    content = render_xlsx(title="History", letterhead=Letterhead("MJ Test", "Test address", "0123456", description="Khmer description\nEnglish description"), columns=columns,
                          rows=[{"description": "=HYPERLINK(\"bad\")", "currency": "USD", "amount": Decimal("12.34")},
                                {"description": "Khmer", "currency": "KHR", "amount": Decimal("4000")}])
    sheet = load_workbook(io.BytesIO(content)).active
    assert "MJ Test" in cells(sheet) and "Test address" in cells(sheet) and "0123456" in cells(sheet)
    assert "Khmer description\nEnglish description" in cells(sheet)
    assert not any(cell.data_type == "f" for row in sheet for cell in row)
    assert next(cell for row in sheet for cell in row if cell.value == '=HYPERLINK("bad")').data_type == "s"
    assert str(sheet.page_setup.paperSize) == sheet.PAPERSIZE_A4


@pytest.mark.asyncio
async def test_supplier_history_uses_header_tax_and_supplier_scope(client, db_session):
    from app.modules.setups.models import Supplier, SupplierDebt
    from app.modules.stock.models import Product, StockTransaction, StockTransactionItem
    from app.modules.pos.models import Payment

    headers = await admin_headers(client)
    actor = (await db_session.execute(select(User).where(User.email == "admin@gmail.com"))).scalar_one()
    suffix = uuid.uuid4().hex[:8]
    suppliers = [Supplier(code=f"SUP-{suffix}-{i}", name=f"Supplier-{suffix}-{i}") for i in range(2)]
    product = Product(name=f"Paper-{suffix}", selling_price=1)
    db_session.add_all([*suppliers, product])
    await db_session.flush()
    for index, supplier in enumerate(suppliers):
        purchase = StockTransaction(document_no=f"STI-{suffix}-{index}", transaction_type="STOCK_IN", supplier_id=supplier.id,
                                    transaction_date=datetime(2025, 6, 10, tzinfo=timezone.utc), tax_amount=2, currency="USD", exchange_rate=4100, status="CONFIRMED", created_by=actor.id)
        db_session.add(purchase)
        await db_session.flush()
        db_session.add_all([
            StockTransactionItem(stock_transaction_id=purchase.id, product_id=product.id, quantity=1, unit_cost=10, line_total=10),
            StockTransactionItem(stock_transaction_id=purchase.id, product_id=product.id, quantity=1, unit_cost=5, line_total=5),
        ])
        db_session.add(SupplierDebt(supplier_id=supplier.id, stock_transaction_id=purchase.id, document_no=purchase.document_no,
                                    original_amount=17, paid_amount=2, remaining_amount=15, currency="USD", status="PARTIAL"))
        db_session.add(Payment(payment_no=f"PM-{suffix}-{index}", supplier_id=supplier.id, payment_type="SUPPLIER_DEBT", payment_method="CASH", amount=2,
                               currency="USD", document_currency="USD", created_by=actor.id, created_at=datetime(2025, 6, 11, tzinfo=timezone.utc)))
    await db_session.commit()
    response = await client.post("/api/v1/export/system", headers=headers,
                                 json={"scope": "supplier", "supplier_id": str(suppliers[0].id), "start_date": "2025-06-01", "end_date": "2025-06-30"})
    assert response.status_code == 200, response.text
    workbook = load_workbook(io.BytesIO(response.content))
    assert workbook.sheetnames == ["General Report", "Purchases", "Purchase Lines", "Purchase Returns", "Payables", "Payments"]
    assert f"STI-{suffix}-0" in cells(workbook["Purchases"])
    assert f"STI-{suffix}-1" not in cells(workbook["Purchases"])
    assert 17 in cells(workbook["Purchases"])  # 10 + 5 + 2 tax, counted ONCE
    assert 15 in cells(workbook["Payables"])
    assert f"PM-{suffix}-0" in cells(workbook["Payments"])
    assert f"PM-{suffix}-1" not in cells(workbook["Payments"])

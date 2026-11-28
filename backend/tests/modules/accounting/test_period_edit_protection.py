import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select

from app.modules.pos.models import Payment
from app.modules.pos.models import Sale
from app.modules.accounting.models import AccountingPeriod
from app.modules.accounting.service import AccountingService
from app.core.database import SessionFactory
from app.modules.stock.models import StockMovement, StockTransaction
from tests.modules.pos.helpers import make_customer, make_stocked_product
from tests.utils import admin_headers, create_user_with_role, login


@pytest.fixture(autouse=True)
async def isolated_period_windows(db_session):
    # The suite uses a dedicated *_test database; each case owns its timeline.
    await db_session.execute(delete(AccountingPeriod))
    await db_session.commit()
    yield
    await db_session.execute(delete(AccountingPeriod))
    await db_session.commit()


async def create_period(client, headers, start, end):
    response = await client.post('/api/v1/admin/accounting-periods', headers=headers, json={
        'period_name': f'Protected-{uuid4().hex[:8]}', 'start_date': str(start), 'end_date': str(end),
    })
    assert response.status_code == 201, response.text
    return response.json()['data']


@pytest.mark.parametrize('permissions,expected', [(['accounting_period.create'], 201), (['settings.update', 'report.finance'], 403)])
async def test_period_create_is_independent_of_settings(client, db_session, permissions, expected):
    tag = uuid4().hex[:8]
    email = f'period-{tag}@example.com'
    await create_user_with_role(db_session, email=email, password='123456', role_name=f'Period-{tag}', permissions=permissions)
    await db_session.commit()
    token = await login(client, email, '123456')
    headers = {'Authorization': f"Bearer {token['access_token']}"}
    response = await client.post('/api/v1/admin/accounting-periods', headers=headers, json={
        'period_name': f'Create-{tag}', 'start_date': '2093-01-01', 'end_date': '2093-01-31',
    })
    assert response.status_code == expected, response.text
    if expected == 201:
        path = f"/api/v1/admin/accounting-periods/{response.json()['data']['id']}"
        assert (await client.get(path, headers=headers)).status_code == 200
        assert (await client.post(path + '/close', headers=headers)).status_code == 403
        assert (await client.post(path + '/reopen', headers=headers, json={'reason': 'Denied'})).status_code == 403
        assert (await client.patch(path, headers=headers, json={'start_date': '2093-01-02', 'end_date': '2093-01-30'})).status_code == 403
        assert (await client.patch('/api/v1/admin/settings', headers=headers, json={'values': {}})).status_code == 403


async def make_document(client, headers, kind):
    tag = uuid4().hex[:8]
    product = await make_stocked_product(client, headers, sku=f'LOCK-{tag}', name=f'Lock product {tag}', qty='10')
    original = datetime.now(timezone.utc) - timedelta(days=60)
    if kind == 'sale':
        customer = await make_customer(client, headers, code=f'LOCK-{tag}', name=f'Lock customer {tag}')
        response = await client.post('/api/v1/pos/sales', headers=headers, json={
            'sale_date': original.isoformat(), 'customer_id': customer['id'],
            'payment_method': 'CUSTOMER_DEBT', 'amount_received': '2',
            'items': [{'product_id': product['id'], 'quantity': '2'}],
        })
        path = '/api/v1/pos/sales'
        debt_path = f"/api/v1/customers/{customer['id']}/debts"
    else:
        supplier = (await client.post('/api/v1/suppliers', headers=headers, json={'name': f'Lock supplier {tag}'})).json()['data']
        response = await client.post('/api/v1/stock/in', headers=headers, json={
            'transaction_date': original.isoformat(), 'supplier_id': supplier['id'], 'paid_amount': '2',
            'items': [{'product_id': product['id'], 'quantity': '2', 'unit_cost': '2'}],
        })
        path = '/api/v1/stock/in'
        debt_path = f"/api/v1/suppliers/{supplier['id']}/debts"
    assert response.status_code == 201, response.text
    return product, response.json()['data'], original, path, debt_path


@pytest.mark.parametrize('kind', ['sale', 'purchase'])
@pytest.mark.parametrize('move_date', [False, True])
async def test_closed_original_blocks_edit_even_when_moved_to_today_and_rolls_back(client, db_session, kind, move_date):
    headers = await admin_headers(client)
    product, document, original, path, debt_path = await make_document(client, headers, kind)
    path += f"/{document['id']}"
    period = await create_period(client, headers, (original - timedelta(days=1)).date(), (original + timedelta(days=1)).date())
    period_path = f"/api/v1/admin/accounting-periods/{period['id']}"
    assert (await client.post(period_path + '/close', headers=headers)).status_code == 200

    async def snapshot():
        if kind == 'sale':
            detail = (await client.get(path, headers=headers)).json()['data']
        else:
            response = await client.get('/api/v1/reports/purchases', headers=headers, params={
                'q': document['document_no'], 'start_date': str((original - timedelta(days=1)).date()),
                'end_date': str((original + timedelta(days=1)).date()),
            })
            assert response.status_code == 200, response.text
            detail = response.json()['data']
        return (
            detail,
            (await client.get(debt_path, headers=headers)).json()['data'],
            (await client.get(f"/api/v1/products/{product['id']}", headers=headers)).json()['data']['quantity'],
            await db_session.scalar(select(func.count()).select_from(StockMovement)),
            await db_session.scalar(select(func.count()).select_from(Payment)),
        )

    before = await snapshot()
    payload = {'items': [{'product_id': product['id'], 'quantity': '3', **({'unit_cost': '2'} if kind == 'purchase' else {})}]}
    if move_date:
        payload['sale_date' if kind == 'sale' else 'transaction_date'] = datetime.now(timezone.utc).isoformat()
    try:
        refused = await client.patch(path, headers=headers, json=payload)
        assert refused.status_code == 409, refused.text
        error = refused.json()['detail']
        assert error['code'] == 'PERIOD_CLOSED'
        for text in (period['period_name'], period['start_date'], period['end_date'], 'not saved', 'authorized administrator', 'open period'):
            assert text in error['message']
        assert await snapshot() == before
        # The period itself has the same actionable error when edited directly.
        frozen = await client.patch(period_path, headers=headers, json={'start_date': period['start_date'], 'end_date': period['end_date']})
        assert frozen.status_code == 409
        assert frozen.json()['detail']['code'] == 'PERIOD_CLOSED'
    finally:
        reopened = await client.post(period_path + '/reopen', headers=headers, json={'reason': 'Reviewed edit protection test'})
        assert reopened.status_code == 200, reopened.text


@pytest.mark.parametrize('kind', ['sale', 'purchase'])
async def test_open_original_cannot_be_redated_into_closed_period(client, kind):
    headers = await admin_headers(client)
    product, document, original, path, _ = await make_document(client, headers, kind)
    target = original - timedelta(days=10)
    period = await create_period(client, headers, (target - timedelta(days=1)).date(), (target + timedelta(days=1)).date())
    period_path = f"/api/v1/admin/accounting-periods/{period['id']}"
    assert (await client.post(period_path + '/close', headers=headers)).status_code == 200
    try:
        response = await client.patch(f"{path}/{document['id']}", headers=headers, json={
            'sale_date' if kind == 'sale' else 'transaction_date': target.isoformat(),
            'items': [{'product_id': product['id'], 'quantity': '3', **({'unit_cost': '2'} if kind == 'purchase' else {})}],
        })
        assert response.status_code == 409, response.text
        assert response.json()['detail']['code'] == 'PERIOD_CLOSED'
    finally:
        assert (await client.post(period_path + '/reopen', headers=headers, json={'reason': 'Protection test complete'})).status_code == 200


async def test_purchase_edit_without_date_preserves_original_date(client):
    headers = await admin_headers(client)
    product, document, original, path, _ = await make_document(client, headers, 'purchase')
    response = await client.patch(f"{path}/{document['id']}", headers=headers, json={
        'items': [{'product_id': product['id'], 'quantity': '3', 'unit_cost': '2'}],
    })
    assert response.status_code == 200, response.text
    date = response.json()['data']['transaction_date']
    assert datetime.fromisoformat(date.replace('Z', '+00:00')) == original
    assert Decimal(response.json()['data']['total_amount']) == 6


async def test_exact_purchase_lookup_resolves_old_document_outside_report_window(client):
    headers = await admin_headers(client)
    _, document, original, _, _ = await make_document(client, headers, 'purchase')
    recent = await client.get('/api/v1/reports/purchases', headers=headers, params={'q': document['document_no']})
    assert recent.status_code == 200, recent.text
    assert recent.json()['data'] == []
    exact = await client.get('/api/v1/reports/purchases', headers=headers, params={'transaction_id': document['id']})
    assert exact.status_code == 200, exact.text
    rows = exact.json()['data']
    assert len(rows) == 1
    assert rows[0]['transaction_id'] == document['id']
    assert rows[0]['supplier_id'] is not None
    assert datetime.fromisoformat(rows[0]['transaction_date'].replace('Z', '+00:00')) == original


@pytest.mark.parametrize('kind', ['sale', 'purchase'])
async def test_edit_waits_for_period_timeline_before_locking_document(client, kind):
    headers = await admin_headers(client)
    product, document, _, path, _ = await make_document(client, headers, kind)
    payload = {'items': [{'product_id': product['id'], 'quantity': '3', **({'unit_cost': '2'} if kind == 'purchase' else {})}]}
    async with SessionFactory() as timeline:
        await AccountingService(timeline)._lock_timeline()
        task = asyncio.create_task(client.patch(f"{path}/{document['id']}", headers=headers, json=payload))
        try:
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(task), timeout=0.25)
            # An edit waiting on close/reopen must not already hold the document
            # row needed by another posting that holds a shared timeline lock.
            async with SessionFactory() as probe:
                model = Sale if kind == 'sale' else StockTransaction
                await probe.execute(select(model.id).where(model.id == document['id']).with_for_update(nowait=True))
                await probe.commit()
        finally:
            await timeline.commit()
        response = await asyncio.wait_for(task, timeout=10)
        assert response.status_code == 200, response.text


@pytest.mark.parametrize('kind', ['sale', 'purchase'])
async def test_current_period_return_of_old_closed_document_still_allowed(client, kind):
    headers = await admin_headers(client)
    _, document, original, path, _ = await make_document(client, headers, kind)
    period = await create_period(client, headers, (original - timedelta(days=1)).date(), (original + timedelta(days=1)).date())
    period_path = f"/api/v1/admin/accounting-periods/{period['id']}"
    assert (await client.post(period_path + '/close', headers=headers)).status_code == 200
    key, lines = ('sale_item_id', 'items') if kind == 'sale' else ('stock_transaction_item_id', 'lines')
    response = await client.post(f"{path}/{document['id']}/return", headers=headers, json={
        'reason': 'Approved correction in the current open period',
        lines: [{key: document['items'][0]['id'], 'quantity': '1', 'restock': True}],
    })
    assert response.status_code == 201, response.text

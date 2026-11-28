"""Document workflow, authorization, local dates and concurrent period control."""
import asyncio
from datetime import datetime, timezone
import uuid

import pytest
from sqlalchemy import select

from app.core.database import SessionFactory
from app.core.exceptions import ConflictError
from app.modules.accounting.service import assert_period_open
from app.shared.audit.models import AuditLog
from tests.utils import admin_headers, create_user_with_role, login


async def create_period(client, headers, year, name=None, start=None, end=None):
    return await client.post('/api/v1/admin/accounting-periods', headers=headers, json={
        'period_name': name or f'Period-{uuid.uuid4().hex[:8]}',
        'start_date': start or f'{year}-03-01', 'end_date': end or f'{year}-03-31',
    })


@pytest.mark.asyncio
async def test_document_read_edit_close_reopen_is_validated_and_audited(client, db_session):
    headers = await admin_headers(client)
    created = await create_period(client, headers, 2081, name='  March 2081  ')
    assert created.status_code == 201, created.text
    period = created.json()['data']
    path = f"/api/v1/admin/accounting-periods/{period['id']}"
    detail = await client.get(path, headers=headers)
    assert detail.status_code == 200
    assert detail.json()['data']['period_name'] == 'March 2081'
    updated = await client.patch(path, headers=headers, json={
        'period_name': 'March revised 2081', 'start_date': '2081-03-02', 'end_date': '2081-03-30',
    })
    assert updated.status_code == 200, updated.text
    invalid = await client.patch(path, headers=headers, json={'start_date': '2081-02-31', 'end_date': '2081-03-30'})
    assert invalid.status_code == 422
    assert (await client.post(path + '/close', headers=headers)).status_code == 200
    frozen = await client.patch(path, headers=headers, json={'start_date': '2081-03-03', 'end_date': '2081-03-29'})
    assert frozen.status_code == 409
    for body in ({}, {'reason': ''}, {'reason': '   '}):
        refused = await client.post(path + '/reopen', headers=headers, json=body)
        assert refused.status_code == 422
    reopened = await client.post(path + '/reopen', headers=headers, json={'reason': 'Reviewed correction'})
    assert reopened.status_code == 200, reopened.text
    logs = list((await db_session.execute(select(AuditLog).where(AuditLog.entity_id == uuid.UUID(period['id'])).order_by(AuditLog.created_at))).scalars())
    assert [entry.action for entry in logs] == ['CREATE', 'UPDATE', 'CLOSE', 'REOPEN']
    assert logs[-1].new_values['reason'] == 'Reviewed correction'
    assert all(entry.user_id is not None for entry in logs)
    assert logs[-1].old_values['status'] == 'CLOSED'
    assert logs[-1].new_values['status'] == 'OPEN'


@pytest.mark.asyncio
async def test_period_document_permissions_and_blank_name(client, db_session):
    admin = await admin_headers(client)
    period_response = await create_period(client, admin, 2082)
    assert period_response.status_code == 201, period_response.text
    path = f"/api/v1/admin/accounting-periods/{period_response.json()['data']['id']}"
    suffix = uuid.uuid4().hex[:8]
    email = f'finance-reader-{suffix}@test.com'
    await create_user_with_role(db_session, email=email, password='secret123', role_name=f'Finance-reader-{suffix}', permissions=['report.finance'])
    await db_session.commit()
    tokens = await login(client, email, 'secret123')
    headers = {'Authorization': f"Bearer {tokens['access_token']}"}
    assert (await client.get(path, headers=headers)).status_code == 200
    assert (await create_period(client, headers, 2083)).status_code == 403
    assert (await client.patch(path, headers=headers, json={'start_date': '2082-03-02', 'end_date': '2082-03-29'})).status_code == 403
    assert (await client.post(path + '/close', headers=headers)).status_code == 403
    assert (await client.post(path + '/reopen', headers=headers, json={'reason': 'unauthorized'})).status_code == 403
    assert (await client.get(path)).status_code == 401
    assert (await create_period(client, admin, 2084, name='   ')).status_code == 422


@pytest.mark.asyncio
async def test_simultaneous_overlapping_periods_only_create_once(client):
    headers = await admin_headers(client)
    results = await asyncio.gather(
        create_period(client, headers, 2085, start='2085-03-01', end='2085-03-20'),
        create_period(client, headers, 2085, start='2085-03-10', end='2085-03-31'),
    )
    assert sorted(result.status_code for result in results) == [201, 409], [r.text for r in results]


@pytest.mark.asyncio
async def test_closed_period_uses_cambodia_midnight_boundaries(client):
    headers = await admin_headers(client)
    response = await create_period(client, headers, 2086)
    assert response.status_code == 201, response.text
    path = f"/api/v1/admin/accounting-periods/{response.json()['data']['id']}"
    assert (await client.post(path + '/close', headers=headers)).status_code == 200
    async with SessionFactory() as session:
        # March 1 at 00:00 Cambodia is February 28 at 17:00 UTC.
        with pytest.raises(ConflictError):
            await assert_period_open(session, on_date=datetime(2086, 2, 28, 17, tzinfo=timezone.utc), entity='Boundary test')
        await session.rollback()
        # April 1 Cambodia is outside the March period, despite UTC March 31.
        await assert_period_open(session, on_date=datetime(2086, 3, 31, 17, tzinfo=timezone.utc), entity='Boundary test')


@pytest.mark.asyncio
async def test_close_waits_for_inflight_posting_guard(client):
    headers = await admin_headers(client)
    response = await create_period(client, headers, 2087)
    assert response.status_code == 201, response.text
    path = f"/api/v1/admin/accounting-periods/{response.json()['data']['id']}"
    async with SessionFactory() as session:
        await assert_period_open(session, on_date=datetime(2087, 3, 15, tzinfo=timezone.utc), entity='In-flight posting')
        task = asyncio.create_task(client.post(path + '/close', headers=headers))
        try:
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(task), timeout=0.25)
        finally:
            await session.commit()
        closed = await asyncio.wait_for(task, timeout=10)
        assert closed.status_code == 200, closed.text

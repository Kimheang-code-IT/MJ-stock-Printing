"""Destructive-action scopes and rollback are exercised only in a test DB."""
import asyncio
import json
from pathlib import Path
import subprocess

import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.core.exceptions import ConflictError
from app.modules.administration import maintenance
from app.modules.pos.models import Sale
from app.modules.stock.models import Product, StockMovement, StockTransaction
from tests.modules.administration.test_data_maintenance import _seed_activity, maintenance_payload
from tests.utils import admin_headers, create_user_with_role, login


async def count(session, model):
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


@pytest.mark.parametrize('endpoint', ['reset-data', 'clear-transactions'])
async def test_maintenance_requires_confirmation_and_validated_backup(client, db_session, monkeypatch, endpoint):
    headers = await admin_headers(client)
    await _seed_activity(client, headers)
    before = await count(db_session, Sale), await count(db_session, Product), await count(db_session, StockMovement)
    assert (await client.post(f'/api/v1/settings/{endpoint}', headers=headers)).status_code == 422
    payload = maintenance_payload(endpoint == 'reset-data')
    wrong = {**payload, 'confirmation': 'NOT_CONFIRMED'}
    assert (await client.post(f'/api/v1/settings/{endpoint}', json=wrong, headers=headers)).status_code == 409

    async def failed(session):
        raise ConflictError('Recovery verification failed')
    monkeypatch.setattr(maintenance, 'create_verified_recovery', failed)
    result = await client.post(f'/api/v1/settings/{endpoint}', json=payload, headers=headers)
    assert result.status_code == 409
    assert before == (await count(db_session, Sale), await count(db_session, Product), await count(db_session, StockMovement))


async def test_maintenance_denies_unprivileged_users(client, db_session):
    from uuid import uuid4
    user = await create_user_with_role(db_session, email=f'maintenance-{uuid4().hex[:8]}@example.com',
                                      password='123456', role_name=f'viewer-{uuid4().hex[:8]}', permissions=['dashboard.view'])
    await db_session.commit()
    token = await login(client, user.email, '123456')
    headers = {'Authorization': f'Bearer {token["access_token"]}'}
    for reset, endpoint in [(False, 'clear-transactions'), (True, 'reset-data')]:
        response = await client.post(f'/api/v1/settings/{endpoint}', json=maintenance_payload(reset), headers=headers)
        assert response.status_code == 403


async def test_clear_retry_is_idempotent_and_preserves_damage_history(client, db_session, monkeypatch):
    headers = await admin_headers(client)
    seeded = await _seed_activity(client, headers)
    product_id = seeded['product']['id']
    damaged = await client.post('/api/v1/stock/damage', headers=headers,
                               json={'items': [{'product_id': product_id, 'quantity': '0.25', 'reason': 'Damaged'}]})
    assert damaged.status_code == 201, damaged.text
    before = (await client.get(f'/api/v1/products/{product_id}', headers=headers)).json()['data']
    movements = [(str(row.id), str(row.quantity_delta), row.reference_type) for row in (await db_session.scalars(select(StockMovement))).all()]
    calls = []
    async def verified(session):
        calls.append(True)
        await asyncio.sleep(0.05)
        return {'backup_id': 'test.dump', 'restore_verified': True}
    monkeypatch.setattr(maintenance, 'create_verified_recovery', verified)
    payload = maintenance_payload()
    responses = await asyncio.gather(*[client.post('/api/v1/settings/clear-transactions', json=payload, headers=headers) for _ in range(2)])
    assert all(response.status_code == 200 for response in responses), [r.text for r in responses]
    assert len(calls) == 1
    after = (await client.get(f'/api/v1/products/{product_id}', headers=headers)).json()['data']
    for key in ['quantity', 'opening_stock', 'stock_in_qty', 'stock_out_qty', 'damage_qty', 'average_cost']:
        assert before.get(key) == after.get(key), key
    assert movements == [(str(row.id), str(row.quantity_delta), row.reference_type) for row in (await db_session.scalars(select(StockMovement))).all()]
    # Non-purchase inventory documents (damage/adjustments) survive as well.
    assert await db_session.scalar(select(func.count()).select_from(StockTransaction).where(StockTransaction.transaction_type == 'DAMAGE')) >= 1
    history = await client.get(f'/api/v1/stock/products/{product_id}/history', headers=headers, params={'type': 'stock_out'})
    assert history.status_code == 200, history.text
    for row in history.json()['data']:
        if row['reference_type'] == 'sale':
            assert row['invoice_available'] is False
    # A repeated old request must not remove a newly posted purchase.
    purchase = await client.post('/api/v1/stock/in', headers=headers,
        json={'paid_amount': '2', 'items': [{'product_id': product_id, 'quantity': '1', 'unit_cost': '2'}]})
    assert purchase.status_code == 201, purchase.text
    assert (await client.post('/api/v1/settings/clear-transactions', json=payload, headers=headers)).status_code == 200
    assert await db_session.scalar(select(func.count()).select_from(StockTransaction).where(StockTransaction.transaction_type == 'STOCK_IN')) == 1


async def test_failed_audit_rolls_back_every_delete(client, db_session, monkeypatch):
    headers = await admin_headers(client)
    await _seed_activity(client, headers)
    before = await count(db_session, Sale), await count(db_session, StockTransaction), await count(db_session, StockMovement)
    async def verified(session):
        return {'backup_id': 'rollback.dump', 'restore_verified': True}
    async def fail(*args, **kwargs):
        raise RuntimeError('audit failure')
    monkeypatch.setattr(maintenance, 'create_verified_recovery', verified)
    monkeypatch.setattr(maintenance, 'record_audit', fail)
    with pytest.raises(RuntimeError, match='audit failure'):
        await client.post('/api/v1/settings/clear-transactions', json=maintenance_payload(), headers=headers)
    assert before == (await count(db_session, Sale), await count(db_session, StockTransaction), await count(db_session, StockMovement))


async def test_real_dump_and_isolated_restore_before_clear(client, db_session, monkeypatch, tmp_path):
    """Use the existing PG16 container clients from Windows; no live DB reads."""
    assert make_url(settings.database_url).database.endswith('_test')
    headers = await admin_headers(client)
    await _seed_activity(client, headers)
    monkeypatch.setattr(settings, 'local_backup_dir', str(tmp_path))
    original_which = maintenance.shutil.which
    monkeypatch.setattr(maintenance.shutil, 'which', lambda name: name if name in ('pg_dump', 'pg_restore') else original_which(name))

    def container_client(command):
        name = Path(command[0]).stem
        args = list(command[1:])
        dump_path = None
        if name == 'pg_dump':
            index = args.index('--file')
            dump_path = Path(args[index + 1])
            del args[index:index + 2]
            source = make_url(args[-1])
            assert source.database.endswith('_test')
            args[-1] = source.set(host='127.0.0.1', port=5432).render_as_string(hide_password=False)
            input_bytes = None
        else:
            input_bytes = Path(args.pop()).read_bytes()
            if '--dbname' in args:
                index = args.index('--dbname') + 1
                target = make_url(args[index])
                assert target.database.startswith('mj_restorecheck_')
                args[index] = target.set(host='127.0.0.1', port=5432).render_as_string(hide_password=False)
        run = subprocess.run(['docker', 'exec', '-i', 'mj-stock-management-db', name, *args],
                             input=input_bytes, capture_output=True, timeout=120)
        if dump_path is not None and run.returncode == 0:
            dump_path.write_bytes(run.stdout)
        # Never expose credential-bearing commands in a pytest failure repr.
        return subprocess.CompletedProcess([], run.returncode, '', run.stderr.decode(errors='replace'))

    monkeypatch.setattr(maintenance.backup, '_run_command', container_client)
    response = await client.post('/api/v1/settings/clear-transactions', json=maintenance_payload(), headers=headers)
    assert response.status_code == 200, response.text
    result = response.json()['data']
    assert result['restore_verified'] is True
    path = tmp_path / result['backup_id']
    assert path.is_file() and path.stat().st_size > 0
    manifest = json.loads(path.with_suffix('.json').read_text())
    assert manifest['trigger'] == 'BEFORE_MAINTENANCE'
    assert await count(db_session, Sale) == 0
    assert await count(db_session, StockMovement) > 0

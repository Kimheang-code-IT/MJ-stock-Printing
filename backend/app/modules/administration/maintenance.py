"""Explicit business-data maintenance; administration and recovery files survive."""
from __future__ import annotations

import asyncio
import shutil
import uuid

import asyncpg
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from app.core.config import settings
from app.core.database import Base
from app.core.exceptions import ConflictError
from app.core.redis import cache
from app.modules.accounting.service import _PERIOD_LOCK
from app.modules.backup import service as backup
from app.modules.stock.models import StockTransaction, StockTransactionItem
from app.shared.audit.models import AuditLog
from app.shared.audit.service import record_audit


class MaintenanceRequest(BaseModel):
    confirmation: str
    request_id: str = Field(min_length=8, max_length=100)


FINANCIAL_TABLES = {
    'sales', 'sale_items', 'sale_returns', 'sale_return_items', 'payments',
    'customer_debts', 'supplier_debts', 'purchase_returns', 'purchase_return_items',
    'expenses', 'accounting_periods',
}
INVENTORY_TABLES = {'stock_movements', 'stock_balances', 'stock_transaction_items', 'stock_transactions'}
MASTER_TABLES = {'products', 'product_uom_prices', 'units_of_measure', 'customers', 'suppliers', 'brands', 'categories'}


async def create_verified_recovery(session) -> dict:
    """Back up the locked source, restore into a throwaway DB, compare counts.

    A failed/missing backup or unavailable restore privilege prevents deletion.
    Only the generated restore-check database is ever dropped here.
    """
    expected = {table.name: (await session.execute(select(func.count()).select_from(table))).scalar_one()
                for table in Base.metadata.sorted_tables}
    result = await backup.run_backup(trigger='BEFORE_MAINTENANCE', keep_versions=len(await backup.list_local_backups()) + 1)
    if result.get('status') != 'COMPLETED':
        raise ConflictError('No data removed. A verified recovery backup is required; check Backup settings and PostgreSQL client tools.')
    path = backup._dump_dir() / result['id']
    restore_name = 'mj_restorecheck_' + uuid.uuid4().hex
    source_url = make_url(settings.database_url).set(drivername='postgresql')
    admin = restored = None
    created = False
    try:
        admin = await asyncpg.connect(source_url.set(database='postgres').render_as_string(hide_password=False))
        await admin.execute(f'CREATE DATABASE "{restore_name}" TEMPLATE template0')
        created = True
        target_url = source_url.set(database=restore_name).render_as_string(hide_password=False)
        restored_result = await asyncio.to_thread(backup._run_command, [
            shutil.which('pg_restore') or 'pg_restore', '--exit-on-error', '--no-owner', '--no-privileges',
            '--dbname', target_url, str(path),
        ])
        if restored_result.returncode != 0:
            raise RuntimeError('Restore check failed')
        restored = await asyncpg.connect(target_url)
        for name, expected_count in expected.items():
            if await restored.fetchval(f'SELECT count(*) FROM "{name}"') != expected_count:
                raise RuntimeError('Restored row counts differ')
    except Exception as exc:
        raise ConflictError('No data removed. The recovery backup could not pass an isolated restore check. Check PostgreSQL restore tools and database-creation permission.') from exc
    finally:
        if restored is not None:
            await restored.close()
        if admin is not None:
            try:
                if created:
                    await admin.execute(f'DROP DATABASE "{restore_name}" WITH (FORCE)')
            finally:
                await admin.close()
    return {'backup_id': result['id'], 'restore_verified': True}


async def maintain_business_data(session, *, actor, payload: MaintenanceRequest, reset: bool) -> dict:
    scope = 'reset_business_data' if reset else 'clear_transactions'
    required = 'RESET_BUSINESS_DATA' if reset else 'CLEAR_TRANSACTIONS'
    if payload.confirmation != required:
        raise ConflictError('Confirm the exact maintenance action before continuing.')
    request_id = uuid.uuid5(uuid.NAMESPACE_URL, f'mj-maintenance:{actor.id}:{payload.request_id}')
    try:
        await session.execute(text("SET LOCAL lock_timeout = '5s'"))
        # Wait for existing postings, then exclude new postings/period edits.
        await session.execute(text(f'SELECT pg_advisory_xact_lock({_PERIOD_LOCK})'))
        previous = (await session.execute(select(AuditLog).where(
            AuditLog.entity_type == 'system_maintenance', AuditLog.entity_id == request_id,
        ))).scalar_one_or_none()
        if previous:
            if previous.action != scope:
                raise ConflictError('This request was already used for a different maintenance action.')
            result = dict(previous.new_values)
            await session.rollback()
            await cache.delete_prefix('dashboard:')
            return result
        # SHARE ROW EXCLUSIVE blocks writes, but permits pg_dump's read locks.
        names = ', '.join(f'"{table.name}"' for table in sorted(Base.metadata.tables.values(), key=lambda t: t.name))
        await session.execute(text(f'LOCK TABLE {names} IN SHARE ROW EXCLUSIVE MODE'))
        recovery = await create_verified_recovery(session)
        targets = FINANCIAL_TABLES | (INVENTORY_TABLES | MASTER_TABLES if reset else set())
        removed = {}
        for table in reversed(Base.metadata.sorted_tables):
            if table.name in targets:
                deleted = await session.execute(delete(table))
                removed[table.name] = deleted.rowcount
        if not reset:
            # STOCK_IN is the purchase record. All materialized quantities and
            # immutable inventory movements, including opening/damage, survive.
            purchases = select(StockTransaction.id).where(StockTransaction.transaction_type == 'STOCK_IN')
            items = await session.execute(delete(StockTransactionItem).where(StockTransactionItem.stock_transaction_id.in_(purchases)))
            headers = await session.execute(delete(StockTransaction).where(StockTransaction.transaction_type == 'STOCK_IN'))
            removed.update(stock_transaction_items=items.rowcount, stock_transactions=headers.rowcount)
        else:
            # Default catalog and walk-in entry are required for a usable POS.
            # Preserve issued sequence counters; never reuse historical numbers.
            from app.modules.setups.models import Customer
            from app.modules.setups.service import seed_default_uoms
            from app.shared.documents import allocate_document_number
            await seed_default_uoms(session)
            session.add(Customer(code=await allocate_document_number(session, 'CUSTOMER'),
                                 name='Walk-in Customer', is_walk_in=True))
            await session.flush()
        result = {
            'cleared': True, 'scope': scope, 'requiresReauth': False,
            'message': 'Business data reset; administration preserved' if reset else 'Transactions removed; inventory and administration preserved',
            'removed': removed, **recovery,
        }
        await record_audit(session, action=scope, module='administration', user_id=actor.id,
                           entity_type='system_maintenance', entity_id=request_id, new_values=result)
        await session.commit()
    except DBAPIError as exc:
        await session.rollback()
        if getattr(exc.orig, 'sqlstate', None) in ('55P03', '40P01'):
            raise ConflictError('The system is busy posting or editing data. No data was removed; wait for other users to finish and try again.') from exc
        raise
    except BaseException:
        await session.rollback()
        raise
    await cache.delete_prefix('dashboard:')
    return result

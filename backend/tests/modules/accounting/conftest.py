"""Accounting suite bootstrap: wipe accounting scaffolding once per session.

The test database persists between runs (business rows included); leftover
periods/settings from a previous session would flip period-blocking
assertions. Business rows (sales, debts, payments, stock) are NEVER touched
here.
"""

import pytest
from sqlalchemy import text


@pytest.fixture(autouse=True, scope="session")
async def _clean_accounting_scaffolding(_prepare_database):
    """Runs once per session; wipes accounting scaffolding so leftover
    periods/settings from a previous run cannot flip period-blocking
    assertions. Business rows are NEVER touched."""
    from app.core.database import SessionFactory

    statements = (
        "DELETE FROM accounting_periods",
        "DELETE FROM system_settings WHERE group_name = 'accounting' OR key LIKE 'accounting.%'",
    )
    async with SessionFactory() as session:
        for statement in statements:
            await session.execute(text(statement))
        await session.commit()
    yield

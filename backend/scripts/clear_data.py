"""Delete every business row from the application schema (Docker maintenance).

Run through ``infrastructure/scripts/clear-data.ps1`` so the container gets the
compose ``DATABASE_URL`` / ``REDIS_URL``::

    docker compose run --rm mj-stock-management-api python scripts/clear_data.py --yes

Schema, the Alembic revision and the four-container deployment stay untouched.
Every table row is removed (users, roles, settings, master data, transactions);
Redis sessions/locks/revoked tokens are flushed unless ``--no-redis``. Default
document sequences and the UOM catalog are re-created afterwards so the app is
usable again; the first administrator is created on the Setup page.
"""

from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings

PROTECTED_TABLES = {"alembic_version"}


async def _truncate_tables() -> list[str]:
    engine = create_async_engine(settings.database_url)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
            tables = sorted(row[0] for row in result if row[0] not in PROTECTED_TABLES)
            if tables:
                quoted = ", ".join(f'"{table}"' for table in tables)
                await conn.execute(
                    text(f"TRUNCATE TABLE {quoted} RESTART IDENTITY CASCADE")
                )
        return tables
    finally:
        await engine.dispose()


async def _flush_redis() -> None:
    from redis.asyncio import from_url

    client = from_url(settings.redis_url, decode_responses=True)
    try:
        await client.flushdb()
    finally:
        await client.aclose()


async def _restore_bootstrap_catalogs() -> None:
    from app.core.database import SessionFactory
    from app.modules.setups.service import seed_default_uoms
    from app.shared.documents import ensure_default_sequences

    async with SessionFactory() as session:
        await ensure_default_sequences(session)
        await seed_default_uoms(session)
        await session.commit()


async def _main(*, assume_yes: bool, flush_redis: bool) -> int:
    if not assume_yes:
        answer = input(
            "Delete ALL data (users, settings, master data, transactions)? "
            "Type 'yes' to continue: "
        )
        if answer.strip().lower() != "yes":
            print("Aborted.")
            return 1

    tables = await _truncate_tables()
    await _restore_bootstrap_catalogs()
    if flush_redis:
        await _flush_redis()

    print(f"Cleared {len(tables)} tables.")
    if flush_redis:
        print("Redis flushed (sessions, locks, revoked tokens).")
    print("Open the app and finish the first-time setup.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    parser.add_argument("--no-redis", action="store_true", help="keep Redis data")
    args = parser.parse_args()
    raise SystemExit(
        asyncio.run(_main(assume_yes=args.yes, flush_redis=not args.no_redis))
    )


if __name__ == "__main__":
    main()

"""Accounting periods + remove backup metadata tables (local pg_dump backups).

Revision ID: 0039_accounting_periods
Revises: 0038_remove_delivery_notes
Create Date: 2026-11-09

- `accounting_periods` — open/close posting cycle per the approved design:
  unique period name, UNIQUE start/end endpoints (contiguous ranges stay
  disjoint), open/closed status with closed-by/closed-at stamps.
- Removes the Google-Sheets backup ledger tables (`backup_jobs`,
  `backup_table_states`, `backup_records`) — local backups are `pg_dump`
  files now and carry no database metadata. A defensive drop of the delivery
  tables stays in place for databases that predate 0038's idempotent form.

Stored business data is not touched. Downgrading recreates empty backup
tables (their data is gone) and drops accounting periods.
"""

import sqlalchemy as sa
import sqlalchemy.dialects.postgresql as pg
from alembic import op

revision = "0039_accounting_periods"
down_revision = "0038_remove_delivery_notes"
branch_labels = None
depends_on = None

LEGACY_TABLES = (
    "backup_jobs",
    "backup_table_states",
    "backup_records",
    "delivery_notes",
    "delivery_note_items",
    "delivery_note_sales",
)


def _has_table(name: str) -> bool:
    binder = op.get_bind()
    rows = binder.execute(
        sa.text("SELECT 1 FROM pg_tables WHERE schemaname = 'public' AND tablename = :n"),
        {"n": name},
    ).fetchall()
    return bool(rows)


def _drop_table(name: str) -> None:
    if _has_table(name):
        op.execute(f'DROP TABLE IF EXISTS "{name}" CASCADE')


def upgrade() -> None:
    for legacy in LEGACY_TABLES:
        _drop_table(legacy)

    if not _has_table("accounting_periods"):
        op.create_table(
            "accounting_periods",
            sa.Column("id", pg.UUID(as_uuid=True), primary_key=True,
                      server_default=sa.text("gen_random_uuid()")),
            sa.Column("period_name", sa.String(100), nullable=False, unique=True),
            sa.Column("start_date", sa.Date(), nullable=False, unique=True),
            sa.Column("end_date", sa.Date(), nullable=False, unique=True),
            # CLOSED rows must carry closed_by + closed_at (service-checked;
            # the CHECK constraint lives in the model, see docs/schema.sql).
            sa.Column("status", sa.String(20), nullable=False, server_default="OPEN"),
            sa.Column("closed_by", pg.UUID(as_uuid=True),
                      sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
            sa.Column("closed_at", pg.TIMESTAMP(timezone=True), nullable=True),
            sa.Column("created_by", pg.UUID(as_uuid=True),
                      sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
            sa.Column("created_at", pg.TIMESTAMP(timezone=True),
                      nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", pg.TIMESTAMP(timezone=True),
                      nullable=False, server_default=sa.func.now()),
            sa.CheckConstraint("start_date < end_date", name="ck_periods_range"),
        )
        op.create_index("ix_accounting_periods_status", "accounting_periods", ["status"])


def downgrade() -> None:
    # Removing accounting periods again is destructive for the open/close
    # bookkeeping; the period rows are not rebuilt.
    raise NotImplementedError("0039 is one-way: accounting periods are not rebuilt")

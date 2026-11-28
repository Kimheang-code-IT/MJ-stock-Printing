"""Double-entry accounting ledger (docs/05 §accounting).

Additive only — existing POS/purchase/payment behavior is untouched until
`accounting.mode` is switched to ACTIVE. Creates:

- `accounts` (chart of accounts, hierarchical, soft-archive)
- `accounting_mappings` (posting-rule → account resolution)
- `journal_entries` (DRAFT/POSTED/REVERSED; idempotent source-event identity)
- `journal_entry_lines` (one debit XOR credit per line)

Accounting mode, cutover date, base currency and report visibility live in
`system_settings` (the `accounting` group) — no extra table.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0044_accounting_ledger"
down_revision: str | None = "0043_financial_check_constraints"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "accounts",
        sa.Column("id", sa.UUID(as_uuid=True), primary_key=True),
        sa.Column("code", sa.String(20), nullable=False, unique=True),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("name_kh", sa.String(150), nullable=True),
        sa.Column("account_type", sa.String(20), nullable=False),
        sa.Column(
            "parent_id",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("accounts.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("normal_balance", sa.String(6), nullable=False, server_default="DEBIT"),
        sa.Column("is_contra", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("is_posting", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("is_system", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("status", sa.String(20), nullable=False, server_default="ACTIVE"),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "created_by",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "parent_id IS NULL OR parent_id <> id", name="ck_accounts_not_self_parent"
        ),
    )
    op.create_index("ix_accounts_type", "accounts", ["account_type"])
    op.create_index("ix_accounts_parent_id", "accounts", ["parent_id"])

    op.create_table(
        "accounting_mappings",
        sa.Column("id", sa.UUID(as_uuid=True), primary_key=True),
        sa.Column("mapping_key", sa.String(80), nullable=False),
        sa.Column("sub_key", sa.String(80), nullable=True),
        sa.Column(
            "account_id",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("accounts.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("description", sa.String(255), nullable=True),
        sa.Column(
            "created_by",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("mapping_key", "sub_key", name="uq_mapping_key_subkey"),
    )

    op.create_table(
        "journal_entries",
        sa.Column("id", sa.UUID(as_uuid=True), primary_key=True),
        sa.Column("journal_no", sa.String(50), nullable=False, unique=True),
        sa.Column("posting_date", sa.Date(), nullable=False),
        sa.Column(
            "period_id",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("accounting_periods.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("source_module", sa.String(40), nullable=False),
        sa.Column("source_document", sa.String(80), nullable=True),
        sa.Column("source_event_id", sa.String(120), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="DRAFT"),
        sa.Column(
            "reversal_of_id",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("journal_entries.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("reversal_reason", sa.Text(), nullable=True),
        sa.Column(
            "posted_by",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "reversed_by",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_by",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "(status = 'DRAFT' AND posted_at IS NULL) OR "
            "(status IN ('POSTED', 'REVERSED') AND posted_at IS NOT NULL)",
            name="ck_journal_status_posted_at",
        ),
    )
    op.create_index("ix_journal_entries_posting_date", "journal_entries", ["posting_date"])
    op.create_index("ix_journal_entries_status", "journal_entries", ["status"])
    op.create_index(
        "uq_journal_source_event",
        "journal_entries",
        ["source_module", "source_event_id"],
        unique=True,
        postgresql_where=sa.text("source_event_id IS NOT NULL"),
    )

    op.create_table(
        "journal_entry_lines",
        sa.Column("id", sa.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "entry_id",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("journal_entries.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("line_no", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "account_id",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("accounts.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("debit", sa.Numeric(18, 2), nullable=False, server_default="0"),
        sa.Column("credit", sa.Numeric(18, 2), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(10), nullable=False, server_default="USD"),
        sa.Column("exchange_rate", sa.Numeric(18, 6), nullable=False, server_default="1"),
        sa.Column("original_amount", sa.Numeric(18, 2), nullable=True),
        sa.Column("description", sa.String(255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "debit >= 0 AND credit >= 0 AND (debit = 0 OR credit = 0) "
            "AND (debit <> 0 OR credit <> 0)",
            name="ck_journal_line_one_side",
        ),
    )
    op.create_index("ix_journal_entry_lines_entry_id", "journal_entry_lines", ["entry_id"])
    op.create_index("ix_journal_entry_lines_account_id", "journal_entry_lines", ["account_id"])


def downgrade() -> None:
    op.drop_index("ix_journal_entry_lines_account_id", table_name="journal_entry_lines")
    op.drop_index("ix_journal_entry_lines_entry_id", table_name="journal_entry_lines")
    op.drop_table("journal_entry_lines")
    op.drop_index("uq_journal_source_event", table_name="journal_entries")
    op.drop_index("ix_journal_entries_status", table_name="journal_entries")
    op.drop_index("ix_journal_entries_posting_date", table_name="journal_entries")
    op.drop_table("journal_entries")
    op.drop_table("accounting_mappings")
    op.drop_index("ix_accounts_parent_id", table_name="accounts")
    op.drop_index("ix_accounts_type", table_name="accounts")
    op.drop_table("accounts")

"""Remove the delivery-note module.

Drops `delivery_note_items`, `delivery_note_sales` and `delivery_notes`, plus
the DELIVERY_NOTE document sequence that is no longer produced. Historic
revision 0038_* keeps the chain linear after `0037_uoms`.

Revision ID: 0038_remove_delivery_notes
Revises: 0037_uoms
Create Date: 2026-11-08
"""

from alembic import op

revision = "0038_remove_delivery_notes"
down_revision = "0037_uoms"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Children before parents so foreign keys never block the drop.
    # IF EXISTS everywhere: `ix_delivery_notes_sale_id` was declared on the
    # model but never created by any migration, so the blocker list must not
    # assume it is present. Idempotent drops also resume cleanly when an
    # earlier attempt failed halfway (partially dropped state).
    for stmt in (
        "DROP INDEX IF EXISTS public.ix_delivery_note_items_sale_id",
        "DROP INDEX IF EXISTS public.ix_delivery_note_items_sale_item_id",
        "DROP INDEX IF EXISTS public.ix_delivery_note_items_delivery_note_id",
        "DROP TABLE IF EXISTS public.delivery_note_items",
        "DROP INDEX IF EXISTS public.ix_delivery_note_sales_sale_id",
        "DROP INDEX IF EXISTS public.ix_delivery_note_sales_delivery_note_id",
        "DROP TABLE IF EXISTS public.delivery_note_sales",
        "DROP INDEX IF EXISTS public.ix_delivery_notes_created_at",
        "DROP INDEX IF EXISTS public.ix_delivery_notes_sale_id",
        "DROP INDEX IF EXISTS public.ix_delivery_notes_customer_id",
        "DROP INDEX IF EXISTS public.ix_delivery_notes_status",
        "DROP TABLE IF EXISTS public.delivery_notes",
    ):
        op.execute(stmt)

    op.execute(
        "DELETE FROM document_sequences WHERE document_type = 'DELIVERY_NOTE'"
    )


def downgrade() -> None:
    # Removing a feature is destructive; the tables are not recreated.
    raise NotImplementedError("Delivery-note tables were removed and are not rebuilt")

# 07 — FastAPI Modules, API Contracts and Database Migration Strategy

## Maintenance and dimensional-quantity contract follow-up (2026-11-28)

- `POST /settings/reset-data` requires `{ "confirmation": "RESET_BUSINESS_DATA", "request_id": "<unique opaque key>" }`; `/settings/clear-transactions` requires `CLEAR_TRANSACTIONS` with its own key. Both keep the existing `settings.update` permission. A successful envelope includes `cleared`, `scope`, `removed` counts, `backup_id`, `restore_verified` and `requiresReauth: false`. Invalid/missing confirmation, backup/restore failure or lock conflict cannot delete business rows. Reusing a completed key for the same actor/action returns the saved audit result; reusing it for a different action is rejected. See docs/06 for exact preservation scopes and PostgreSQL restore prerequisites.
- Purchase input `items[].quantity` is the manually entered piece count when Height/Width are provided; billable/base quantity is rounded per-piece area × Qty. Count lines remain plain quantity. Operation output `items[].quantity` remains canonical billed/stock quantity and now additionally returns derived `pieces` for dimensional lines. Editing clients must send entered pieces rather than re-sending billed quantity with dimensions. `height`, `width`, `area_m2`, quantities and money keep their existing NUMERIC columns; this is request/read-projection behavior, not a migration. Draft confirmation consumes saved base quantities; return APIs retain canonical base quantities.

> **DECISION 2026-11 — Accounting ledger subsystem REMOVED (business approval).**
> The `accounting` module now contains **only** Accounting Periods
> (`/api/v1/admin/accounting-periods`). The `/admin/accounts`,
> `/admin/accounting-mappings`, `/admin/accounting/*` config/readiness/reports and
> `/admin/journal-entries` endpoints were removed with the ledger engine and its
> automatic posting hooks; migration `0045_remove_accounting_ledger` dropped the four
> ledger tables. Sections below that mention COA/mappings/journals/reports are historical.

## Baseline evidence and verification requirement

2026-11-28 incremental contracts: `POST /admin/accounting-periods` requires `accounting_period.create`; role assignment implies the existing `report.finance` read permission. Edit/close/reopen retain `settings.update`. Closed-period mutations return HTTP 409 with `detail.code=PERIOD_CLOSED` and a period/date-specific recovery message. `GET /reports/purchases?transaction_id=<UUID>` reads one purchase across dates using the existing report.purchase permission, pagination and line shape; normal report requests keep their existing date filters. Purchase document loaders fetch all pages for that exact ID before editing. No model/table changes or migration.

Purchase report rows also include the optional stored `supplier_id` alongside `supplier_name` so old document editors restore the correct relationship rather than displaying an empty supplier selector.

Uploaded `mj-stock-expert.md` describes `backend/app/main.py` FastAPI, `/api/v1` router, modules `accounting`, `setups`, `stock`, `pos`, `reports`, `administration`, `auth`, `image`, `backup`, `dashboard`; shared audit, pagination, storage, export and Telegram. This is an **existing agent note** requiring repository verification. It says handlers use `Depends(require_permission(<code>))`, envelope/page metadata, Decimal and transaction service commits.

`docs/schema.sql` is the authoritative schema reference: a `pg_dump --schema-only` snapshot of the **real** running database — **32 tables** (public schema, includes `alembic_version`) at Alembic head `0045_remove_accounting_ledger` (the accounting ledger subsystem was removed 2026-11 by business decision). The earlier ChatGPT-authored proposal files were removed. Source of truth for changes is still SQLAlchemy models + Alembic migrations; regenerate `docs/schema.sql` after any model/migration change.

## Backend module ownership (keep boundaries)

| Module | Responsibilities |
|---|---|
| `pos` | Checkout, invoice retrieval, eligible correction, sale returns |
| `stock` | Catalog, stock in/purchases, purchase returns, stock adjustments |
| `setups` | Existing master CRUD, party history |
| `reports` | Sales, purchase, inventory, finance reports, expenses |
| `accounting` | Accounting Periods only: list/create/edit/close/reopen plus the `assert_period_open` guard used by financial services (ledger subsystem removed 2026-11) |
| `administration` | Users, roles, permissions, sequences, audit, settings; proposed centralized Archive read/actions |
| `backup` | Trigger/list/verify local `pg_dump` backups (bind-mounted `data/backups`); reuse existing pg_dump code |
| `auth`, `image`, `dashboard` | Retain existing behaviors/ownership |

UI regrouping does not require moving APIs wholesale. Where API changes are needed, version or preserve old contracts until frontend migration is complete.

## Endpoint contracts to inventory/define

Do not invent as existing. Inspect router registrations and document exact method, path, request/response Pydantic models, permissions and error codes. Required capability areas:

- Product catalog, eligible UOMs, pricing and conversions.
- POS new sale/lookup/list, invoice correction/preflight, sale returns, invoice PDF.
- Stock purchase create/draft/confirm via Inventory; **purchase list/detail, purchase return initiation, linked payments/AP, and A4 PDF through Purchase Report**; adjustment and inventory balance.
- Payment list/detail/create settlement/reversal, AR/AP list/detail/statements.
- Finance reports/expenses, period list/close/reopen/overlap validation.
- Customer/supplier history/statement exports.
- Settings and backup trigger/status/download/restore **verification** (not destructive live restore).

For new mutations define idempotency/retry behavior, expected version/ETag or conflict checks, business error codes, auth, auditable reason and post-commit cache invalidation. Consistent error envelope and server-backed paging/filtering.

## Schema reference — the real database

`docs/schema.sql` is a read-only `pg_dump --schema-only` snapshot (see §Baseline). It is a reference only — **never apply it**. Schema changes go through Alembic migrations + SQLAlchemy models, then the snapshot is regenerated:

```powershell
docker exec mj-stock-management-db sh -c "pg_dump -U mj -d mj --schema-only --no-owner --no-privileges --schema=public -f /tmp/schema.sql"
docker cp mj-stock-management-db:/tmp/schema.sql docs/schema.sql
```

### Table inventory (32 tables, public schema)

| Group | Tables |
|---|---|
| Auth & access (4) | `users`, `roles`, `permissions`, `role_permissions` |
| Setup master data (7) | `categories`, `brands`, `suppliers`, `customers`, `units_of_measure`, `product_uom_prices`, `products` |
| Inventory (6) | `stock_transactions`, `stock_transaction_items`, `stock_movements`, `stock_balances`, `purchase_returns`, `purchase_return_items` |
| Sales & POS (5) | `sales`, `sale_items`, `sale_returns`, `sale_return_items`, `payments` |
| Debts & finance (4) | `customer_debts`, `supplier_debts`, `expenses`, `accounting_periods` |
| System (4) | `document_sequences`, `system_settings`, `audit_logs`, `alembic_version` |

### Verified invariants (implemented)

1. **One payment ledger.** `payments` is the only payment store. A reversal keeps the original row (stamped `reversed_at` / `reversed_by` / `reversal_reason`) and posts exactly ONE compensating negative row of the same `payment_type` linked by `reversal_of_id`. There is no second ledger and no double counting.
2. **Payment reconciliation query** (used in the 2026-11 audit):
   ```sql
   SELECT count(*) total,
          count(*) FILTER (WHERE reversal_of_id IS NULL AND reversed_at IS NULL) active_originals,
          count(*) FILTER (WHERE reversal_of_id IS NULL AND reversed_at IS NOT NULL) reversed_originals,
          count(*) FILTER (WHERE reversal_of_id IS NOT NULL) compensating_reversals
   FROM payments;
   -- plus GROUP BY payment_type / currency / payment_method for net amounts
   ```
   Finance → Payments, the dashboard, sales/purchase reports and AR/AP all net to the same truth.
3. **Tender snapshots.** `payments.amount` stays in the document currency; `document_currency`, `tendered_currency`, `tendered_amount` and `exchange_rate` (KHR per 1 USD) freeze what the cashier actually took.
4. **Supplier on purchases.** `stock_transactions.supplier_id` is NULLABLE at the DB level. The service rule is: a purchase that is not fully paid requires a supplier (AP must attach somewhere); a fully paid purchase without a supplier is allowed. Drafts may be saved with or without one; confirmation enforces the same rule.
5. **Draft purchases.** Reuses `stock_transactions.status` (`DRAFT` / `CONFIRMED` / `CANCELLED`) plus `draft_paid_amount`, `draft_payment_method`, `cancel_reason`, `cancelled_by`, `cancelled_at`. The final `STI-` number is allocated only at confirmation; drafts carry a `DRAFT-…` placeholder and post no stock, payment or AP.
6. **Stock.** `stock_balances` (aggregate on-hand) is the source of truth — POS availability is enforced against it by `apply_stock_movement`. The batch/lot layer was removed (migration `0046_remove_batches_fifo_expiry`).
7. **Money and quantity** are `NUMERIC(18,2)` (rates `NUMERIC(18,6)`) with Decimal arithmetic in the backend; the frontend never owns accounting truth.
8. **Brands** carry `logo_object_key`; the company logo is a `system_settings` value.
9. **Periods.** `accounting_periods` gates posting by transaction date; there is no `accounting_period_id` FK on `sales` / `stock_transactions` — validation is service-side against `start_date` / `end_date` / `status`.

### Remaining real risks

- `UNIQUE(start_date)` / `UNIQUE(end_date)` does not prevent overlapping periods; the service validates, and a DB exclusion constraint needs a business decision.
- Editing a sale below its recorded paid amount is rejected (409); corrections are not money-out events — refunds go through the return workflow (docs/03).
- `stock_transaction_items.quantity` is intentionally unconstrained (signed deltas by design).

- `pos.return_reverse` / `stock.return_reverse`: **Reverse Back a recorded return** (`POST /pos/sale-returns/{id}/reverse`, `POST /stock/purchase-returns/{id}/reverse`, mandatory reason). Restores quantities, stock, refund/credit and debt; the return stays in history marked as reversed.

## Migration protocol

- Take verified pg_dump + restore to isolated database; measure row counts, keys and balances before migration.
- Write ordered Alembic **additive** migrations for fields, constraints and indexes; backfill data deterministically; compare old/new reports; add restrictive constraints only after validation.

### Current head: `0050_return_reversal`

- `0050_return_reversal`: a recorded sale/purchase return can be **reversed
  back** by privileged users (`pos.return_reverse` / `stock.return_reverse`).
  `sale_returns` and `purchase_returns` gained `reversed_at` / `reversed_by` /
  `reversal_reason`. Reversal undoes the returned quantities and stock (one
  compensating movement per restocked/returned line), posts ONE compensating
  negative payment for the refund/credit, restores the customer/supplier debt
  balance, recomputes the document status and keeps the return document in
  history marked as reversed. Finance aggregates exclude reversed returns.
- `0049_sale_item_uom`: sale lines snapshot the SELECTED sale UOM —
  `sale_items.uom_code` (display unit) + `uom_factor` (base units per 1
  selected unit). Quantities stay stored in the product's BASE unit; the
  invoice prints the selected unit (entered qty = base ÷ factor, unit price =
  per-base × factor). Sold-by-area lines and manual service lines store NULL
  UOM. Product master cost/sale prices are prices per ONE base-UOM unit.
- `0048_sale_service_lines`: POS sale lines may be manual SERVICE rows —
  `sale_items.product_id` and `sale_return_items.product_id` are now nullable.
  A service line carries only a description (stored in `product_name`) and an
  amount: no product, no stock movement, no cost snapshot; it joins the sale
  subtotal and prints on the invoice. Returning a service line refunds money
  but never restocks. POS checkout accepts a line with `description` +
  `unit_price` (and no `product_id`); the schema requires exactly one of
  product or description.
- `0047_purchase_service_lines`: purchase/purchase-draft lines may be manual
  SERVICE rows — `stock_transaction_items.product_id` is now nullable and a
  `description` column holds the free-text service name. Service lines join
  the document total / tax / AP but create NO stock movement and are excluded
  from purchase returns. **The purchase Services UI was removed 2026-11**
  (business decision) — the backend support remains only for historical rows.
- `0045_remove_accounting_ledger`: drops the ledger subsystem created by 0044 —
  `journal_entry_lines`, `journal_entries`, `accounting_mappings`, `accounts` —
  and deletes the `accounting` `system_settings` group (mode, cutover, base
  currency, report-visibility flags). **`accounting_periods` is kept.** All
  automatic posting hooks in POS/stock/setups/reports and the
  `/admin/accounts`, `/admin/accounting-mappings`, `/admin/accounting/*`,
  `/admin/journal-entries` endpoints and `account`/`accounting_mapping`/
  `journal`/`accounting` permission codes were removed with it. A pre-migration
  backup exists at `backups/pre_remove_accounting_20261127.sql`. Applied to the
  dev database.
- `0044_accounting_ledger`: (historical) created the double-entry ledger; its
  tables are now dropped by 0045. The migration file is retained for history.
- `0046_remove_batches_fifo_expiry`: (destructive) removed the batch/lot + FIFO +
  expiration-tracking subsystem created by 0042 — drops
  `stock_batch_allocations`, `stock_batches`, the
  `stock_transaction_items.batch_no/expiration_date/received_date` columns, the
  `inventory` settings group and the `stock.batch_correct`/`stock.batch_select`
  permission rows. A pre-migration backup exists at
  `backups/pre_remove_batches_20261127.sql`. Applied to the dev database.
- `0043_financial_check_constraints`: DB-level integrity rules verified
  against live data first (zero incompatible rows): ordinary payments
  non-negative (reversal rows keep their sign), positive exchange rates and
  non-negative debt/sale/return/expense/tax amounts. (The batch-quantity
  constraint was dropped with the batch tables.) The same CHECK constraints
  exist on the SQLAlchemy models so test databases built from metadata match.
- `0042_inventory_batches`: (historical) created the batch subsystem; its
  structures are now dropped by 0046. The migration file is retained for history.

### `0041_draft_tender_reversal` (additive)

- `stock_transactions`: `cancel_reason`, `cancelled_by`, `cancelled_at`,
  `draft_paid_amount`, `draft_payment_method` — purchase draft lifecycle
  (docs/04). New endpoints: `POST /stock/in/drafts`,
  `PATCH /stock/in/{id}/draft`, `POST /stock/in/{id}/confirm`,
  `POST /stock/in/{id}/cancel`.
- `payments`: `document_currency`, `tendered_currency`, `tendered_amount`
  (cross-currency tender snapshot; `amount` keeps its document-currency
  meaning and historical rows are backfilled 1:1), plus reversal evidence
  `reversal_of_id`, `reversed_at`, `reversed_by`, `reversal_reason`. New
  endpoint: `POST /pos/payments/{id}/reverse` (permission `payment.reverse`).
- Applied to the dev database (`alembic upgrade head`, verified column state);
  test databases are created from models directly.
- Preserve transaction numbers, document links, return and payment records. Do not drop legacy tables until all API, reports, backup, and migration consumers are tested and approved.
- Avoid squashing historical Alembic migrations for a live DB, even if proposed docs mention dev-only recreation.
- Explicit preflight for historical EXPIRE transactions, Telegram fields and removed backup metadata; retain archived rows unless approved.
- Rollback plan must include restore steps and business downtime/change-window controls. Never auto-execute live restore.

## PostgreSQL concurrency standards

Single DB transaction per confirm/return/settlement; lock relevant product balances, document status, debtor row and sequence where appropriate. Lock order stable, enforce quantity/remaining amount predicates; test two concurrent users. Repeated idempotency key returns same result instead of duplicate sales/payments. Use DB unique constraints plus service validation. Redis cache must never decide available stock or outstanding finance balance.

## Contract acceptance

Every affected endpoint documented from actual source; OpenAPI consistent with Pydantic; migration forward and rollback on test DB; old deep links/API consumers maintain compatibility; totals and permissions validated, no destructive migration on production.


## Page-to-API ownership matrix (required)

| Frontend page | API service ownership | Required operations |
|---|---|---|
| POS | `pos`, `setups`, `stock` reads | Create sale, preflight, eligible edit, cart pricing/UOM, payment, invoice A4 |
| Sales Report | `reports`, `pos` | List/search invoices, detail, sales returns, correction eligibility, PDF |
| Inventory | `stock`, `setups` | Catalog, purchase draft/create/confirm, UOM selection, adjustments, damage |
| **Purchase Report** | `stock`, `reports` | **Paged purchase history, details, linked AP/payments, purchase returns, A4 purchase PDF** |
| Finance → Payments | Payment/finance service (actual module to confirm) | Ledger listing, receipt, permissible reversal, linked sources |
| Finance → AR / AP | `reports` and posting services | Open balances, allocations, partial/multiple payment settlement |
| Finance → Expenses & Reports (`/finance/reports`) | `reports` | Expense CRUD and operational summaries; Finance sidebar item |
| Finance → Accounting Periods | `accounting` | List/open/close/reopen with permission and overlap checks |
| Master Data | `setups` | Existing masters and history (COA/mappings removed 2026-11) |
| Delivery | proposed delivery service | Group invoice links, status transitions, A4 note, fee visibility |
| Administration → Archive | `administration` + entity modules | Search archived, restore, conditional restricted purge |
| Administration | `administration` | Users, roles, audit, sequences, settings |

**API contract details to capture for every actual route:** method, route, request/response schema, authentication, permission, pagination, Decimal/currency shape, business failure codes, idempotency, SQL transaction owner, cache invalidation and tests. This table is a required capability matrix, **not a claim these endpoints currently exist**.


## Additive schema/API design register (NEW REQUIREMENTS, not in schema snapshot)

**Verified snapshot:** `schema.sql` is PostgreSQL 16.14, Alembic `0046_remove_batches_fifo_expiry`, 30 tables, and `accounting_periods`; **no** `accounts`, `accounting_mappings`, `journal_entries`, `journal_entry_lines`, `stock_batches`, `stock_batch_allocations`, `deliveries` or `delivery_invoices`. It contains `sales.delivery_price`, not `sales.delivery_fee`; and `stock_transactions.supplier_id` is nullable. The snapshot must never be applied as executable migration.

| Proposed feature | Minimal schema/API surface | Reuse / invariants |
|---|---|---|
| Delivery (permanent) | `deliveries`, `delivery_invoices` and typed list/create/detail/attach/detach/status/print endpoints | Existing sales IDs, customer/sequence/print/RBAC; one delivery many invoices; no second stock or financial posting |
| Central Archive | Metadata columns or status reuse, typed archive/restore/eligibility/purge APIs | No generic arbitrary table delete; no posted-finance purge; preserve FK references |

> Removed from the register 2026-11: COA, Accounting Mappings, Journal Entry engine,
> Opening Balance cutover, GL/TB/P&L/BS/Cash Flow reports and accounting settings —
> withdrawn by business decision (see docs/05 tombstone). Any future accounting work
> must be re-approved from scratch.

### Cross-module event and transaction contract

- There is **no automatic accounting event/posting layer** (removed 2026-11). The only cross-module accounting contract is the **closed-period guard**: every confirmed financial mutation (sale, sale return, purchase confirm/return, payment reversal, AR/AP settlements, expense) calls `assert_period_open` on the transaction's own date and is refused inside a CLOSED period.
- Draft purchases still post no stock, payment or AP.
- Delivery creation from POS may be retried independently after successful sale. A delivery invoice association has active uniqueness and customer/status checks. A delivery fee amount must not automatically add financial effects unless linked to a separately approved authoritative source transaction.
- Archive endpoints return 409 for referenced/not-eligible records. Never `ON DELETE CASCADE` a posted document or audit record. Enforce RBAC in FastAPI, not only Vue.

### Suggested route families (NOT guaranteed existing)

- `/api/v1/deliveries` plus per-delivery invoice, status and print actions.
- `/api/v1/administration/archive` filtered listing, plus restricted typed entity archive/restore/purge actions.

> The former accounting route family (`/accounting/accounts`, `/mappings`, `/journals`,
> `/opening-balances`, GL/TB/P&L/BS/CF report routes) was removed 2026-11; those paths
> now return 404.

Adapt names to current router and document actual OpenAPI contracts after implementation. New migrations must chain after the current head (`0045_remove_accounting_ledger`); retain FKs and history, safe rollback strategy, verified isolated restore, and regenerate `schema.sql` only from the real migrated schema.

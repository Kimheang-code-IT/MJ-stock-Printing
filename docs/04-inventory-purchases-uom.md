# 04 — Inventory Purchase Entry, Purchase Report, Returns and UOM

> **Dimensional Qty clarification 2026-11-28:** on both POS and Purchase, `m² = Height × Width`, `billed quantity = m² × manual Qty`, and `amount = billed quantity × price/m²`. This is the user's latest rule. Purchase dimensions and Qty support four decimal places; changing dimensions never overwrites Qty. Plain lines without dimensions retain Qty × unit cost. Stored purchase quantities and movements remain in the canonical billed/base unit; API responses additionally derive `pieces` without a schema change. Editing/viewing and printing restore the entered piece count from stored quantity/area, and printing retains saved amounts. Draft confirmation consumes stored billed quantities once. Existing Purchase Return APIs/inputs keep canonical base quantities and existing refund/stock guards.

> **UI visibility 2026-11-28:** fully returned purchases are omitted from the normal Purchase Report workspace and its visible-row export, with return details in Purchase Return. Partial returns keep the original document visible. The Stock In/Stock Out dialogs request `hide_returns=true`: return/reversal movements and fully returned original product entries are excluded before server pagination/counting. Complete `type=all` history and default API history remain unchanged, as do actual stock balances, historical stock aggregates, original document values and finance. Reverse Back restores the original entry's visibility. This display filter does not rewrite stock or payments.

> **DECISION 2026-11-28 — Simplified purchase entry.** New purchases have no UOM selector or conversion controls; entered quantity/cost use the product's base unit and the server supplies its internal stock snapshot. Submit posts stock, payment and AP directly. The Save Draft button and draft explanation are removed from purchase entry. Existing draft records/APIs and historical UOM snapshots remain for compatibility; the older draft/multi-UOM purchase UI descriptions below are historical. Inventory displays the cost column as **Cost Price / m²** without a per-unit suffix; this is a display change, not a conversion or rewrite of stored prices.

> **DECISION 2026-11 — Purchase Service rows REMOVED from the UI.** The purchase
> form shows product lines only (the "Add Service" manual table is gone).
> Manual description+amount service entry lives in **POS** (docs/03). The
> backend keeps the nullable `stock_transaction_items.product_id` +
> `description` support from migration `0047_purchase_service_lines` only for
> historical rows; new purchases cannot create them.
> Also removed 2026-11: the purchase-returns table's **Debt Reduction** and
> **Credit** columns (refund amount remains the single displayed figure).

## One Inventory workspace

Inventory is the **operational purchase-entry and stock-management workspace**. Its internal views are **Products**, **New Purchase / eligible draft editor**, and **Stock Adjustments & Damage**. **Purchase Report is a separate approved main page** for purchase history, detail, purchase returns, printing and payment visibility. Keep existing backend `stock` service boundaries. Preserve `/stock/products` where useful; ensure `/reports/purchases` is preserved; redirect the old standalone purchase-return route to the Purchase Report return context only after parity verification.

## Product catalog

Inventory includes **Opening Stock** and **Damage Stock** columns. The product document's General tab accepts a nonnegative Opening Stock in base units (up to four decimal places). This is the total opening contribution, not a replacement for Current Stock: changing 10 to 8 appends a -2 correction. Saving the same value has no stock effect. New/existing products use the same canonical stock mutation, stock.adjust permission, current accounting-period control and audit trail. Opening movements use `reference_type=opening_stock` and count separately from Total Stock In / Stock Out; Damage Stock is the existing signed damage aggregate. All table aggregates come from complete server history. Existing products default to zero opening contribution until explicitly entered; previous movements are never reclassified. No payment, purchase/AP or financial ledger entry is created. Opening additions use existing average cost (or product cost when no positive stock exists); no new cost input or migration is introduced.

Product pricing follows the product's **Base UOM** (business decision 2026-11): `cost_price` and `selling_price` are the cost/price for ONE base unit — not a hardcoded m². POS product cards show `price / <base UOM>`; purchases prefill the line cost from `cost_price` (per base unit) and both POS and purchases allow per-line UOM switching (any of the product's conversions), converting quantities/costs to and from the base unit (`base = entered × factor`). Sale lines additionally snapshot the selected UOM for the invoice (docs/03, migration `0049_sale_item_uom`).

`products.product_type` is described by earlier requirements as `STOCK` or `SERVICE`, but **the uploaded schema 0043 does not contain this column**; verify the actual service/product classification implemented in source code before modifying it. Product fields include name, category, brand, supplier, purchase UOM, sale UOM, **required base UOM**, cost/selling price, minimum stock, optional image and active/inactive state. Services cannot be used for purchase stock adjustments unless explicitly supported. Never hard-delete referenced products. Search, list filters, low/out of stock, and product detail UOM pricing are available.

### Batch/FIFO/expiration (REMOVED 2026-11)

An earlier no-expiry statement was briefly superseded by an implemented optional
batch feature (migration `0042_inventory_batches`); that feature was then removed
entirely by migration `0046_remove_batches_fifo_expiry` (see the Lifecycle controls
decision above). There are no batch columns, settings or endpoints anymore.

## UOM architecture

Master `units_of_measure`: code, name, symbol and category (the master-level
base/factor metadata was removed with the simplified UOM page; the backend keeps
its columns with default values for compatibility). Product-specific conversions
live on the product's **UOM tab**: `product_uom_prices` rows express
**1 Base UOM = Factor × Convert To UOM** (stored internally as the inverse
`factor_to_base`, i.e. base units per convert unit). Backend validates unit
compatibility and factor > 0. In stock, always store base quantities. Each
sale/purchase/return line must snapshot selected unit, conversion factor and
base quantity.

**Example:** product 'Paper' base `Sheet`. Configure `Ream = 500 Sheets`. Purchase `2 Reams → +1000 Sheets`; sell `100 Sheets → -100`; sell `1 Ream → -500`; remaining `400 Sheets`. Same reusable UOM selector loads eligible product units in both POS and Purchases; purchase cost may be entered/snapshotted per selected UOM even if a default purchase-price master table is not present.

No global conversion of unrelated units (e.g. metres vs m² without width/area rule); product configuration and dimensions determine validity. Prevent unit-factor edits from retroactively affecting historical quantities.

## Purchase lifecycle

Use existing `stock_transactions` with `transaction_type='STOCK_IN'`, not a duplicate purchase table; separate DRAFT/CONFIRMED/CANCELLED lifecycle as specified in proposed design, subject to implemented-schema verification. Purchase editor: supplier, date, optional reference, multiple items, selected purchase UOM, quantity, unit cost, total/currency, optional dimension fields, split payment, note. Confirm in one transaction: validate period and stock inputs → lock state/sequence → persist frozen values → update stock balances and average cost → record payment rows → create AP if unpaid → audit. Reconfirm/retry cannot duplicate stock or payables.

## Purchase return lifecycle

Select original confirmed STOCK_IN, supplier, specific lines, remaining returnable quantities, reason, amount, refund allocation (cash refund / supplier credit / AP reduction according to approved policy); atomically decrease eligible stock, update purchase returned quantity, financial settlement, and immutable return/payment entries. Reject return exceeding remaining purchase quantity or available physical stock when required by policy. Return print/PDF from **Purchase Report**, linked to original purchase and return document.

**Reverse Back (2026-11, migration `0050_return_reversal`):** a recorded purchase return can be undone by privileged users from the Purchase Report returns table (`stock.return_reverse`, mandatory reason). The PRT- document stays in history marked as reversed; returned quantities and stock come back, the supplier debt the return had reduced is restored and any supplier-credit payment gets one compensating negative entry. A reversed return cannot be reversed again.

## Adjustments and damage

Create ADJUSTMENT_IN, ADJUSTMENT_OUT, DAMAGE with reason, operator, time, item UOM and base quantity; protect against negative balances, require confirmation and audit; do not use expiry reasons. Reconcile materialized `stock_balances` against authoritative confirmed transactions periodically using an audited, tested mechanism.

## Stock rebuild caution

`docs/schema.sql` is a read-only reference snapshot of the database, while SQLAlchemy models and Alembic migrations remain the source of truth for schema changes. `stock_balances` is a materialized aggregate kept in sync by the service layer; there is no `sale_items.returned_quantity_in_base` column — returned quantities live on `sale_return_items` and `purchase_return_items`. Define ONE consistent ledger aggregation formula before implementing a balance rebuild, and never double-count returned sales (sales net of returns **and** restocked returns separately). Also review cancellation state, service-only lines and return restock decisions. Stock correction must be verified against cases with partial returns and multiple UOMs.

## Acceptance tests

- Multi-UOM purchase converts to base quantity and stores snapshot.
- Separate purchase methods/currencies produce correct AP and Finance records.
- Retried purchase confirmation posts once even with concurrent cashiers.
- Purchase Report shows original purchase, payments/AP and full/partial returns; purchase return reduces stock and AP/refund/credit correctly.
- DAMAGE and adjustments work; there is no new EXPIRE UI/action, historical transactions remain intact.
- Stock rebuild matches balances on fixture covering sale, partial sale return with restock, purchase return, purchase, damage and cancelled records.


## Purchase Report — required page and UI contract

**Proposed canonical URL:** `/reports/purchases` (already observed in the existing navigation). Purchase Report is not a second purchase-creation form. It is the **single history and document management hub** for supplier purchasing.

### List view

- One shared `DataTable` with columns: document number, date, supplier, item count, subtotal/total with currency, paid amount, AP outstanding, document status, return status, created by, actions.
- Server-side search by document/reference/supplier; filters for date, status, currency, payment state; sorting and pagination; sticky header, scrollable rows, visible footer.
- Action menu: **View**, **Print A4**, **Download PDF**, **View Payments**, **Return Items**, **Edit Draft** (only if eligible), and optional **Cancel Draft** subject to policy.
- Primary shortcut **New Purchase** takes the user to the Inventory purchase form; there must not be a second independent purchase form in Purchase Report.

### Purchase detail

- Header: supplier snapshot/current link, number, date, reference, currency, exchange-rate snapshot, creator, confirmation status, accounting period.
- Lines: product, selected UOM, entered quantity, conversion snapshot, base quantity, entered unit cost, totals and dimensions if applicable.
- Summary: gross/discount/tax as implemented, total, individual payment tenders, AP balance, returned quantity/amount; show links to originating payment rows and purchase-return documents.
- Return dialog uses the ORIGINAL confirmed purchase, calculates remaining returnable quantity in base units, validates available stock and financial outcomes, and requires a reason.
- Print and PDF: Khmer/English **A4 purchase document**, repeat item table header across pages, totals and payment summary. Use the common document renderer while retaining a distinct purchase template.

### Lifecycle controls

> **DECISION 2026-11 — Batch/lot + FIFO + expiration tracking REMOVED (business approval).**
> The optional batch feature (migration `0042_inventory_batches`) was withdrawn by
> migration `0046_remove_batches_fifo_expiry`: `stock_batches`,
> `stock_batch_allocations`, the purchase-line batch columns, the `inventory`
> settings group and the `stock.batch_correct`/`stock.batch_select` permissions are
> gone. Sellable quantity and costing come from `stock_balances`
> (moving-average) and the aggregate movement ledger only; stock health comes
> from the Damage/Adjustment workflow, never from an expiry process.

- **Draft:** may edit in Inventory under same document ID; never create a duplicate on return navigation.
- **Confirmed:** immutable posted facts; correct with approved return/reversal/adjustment rather than rewriting original stock-in amounts.
- **Cancelled:** read-only historical display, with audit evidence.
- **Closed accounting period:** block mutations according to period policy; permit print and history.
- **Split payment:** collected during purchase or later through AP; all component payment records visible in Finance → Payments.

### Draft lifecycle — IMPLEMENTED (migration `0041_draft_tender_reversal`)

The `stock_transactions` table carries `status` (DRAFT / CONFIRMED / CANCELLED),
`confirmed_by`, `idempotency_key`, and now `cancel_reason` / `cancelled_by` /
`cancelled_at` plus the draft's intended payment (`draft_paid_amount`,
`draft_payment_method`). No separate purchase table was added. Behavior:

1. **Draft persistence** — `POST /stock/in/drafts` stores header + items only:
   **no** stock movements, **no** payment rows, **no** supplier debt, and the
   real STI number is deferred to confirmation (drafts carry a `DRAFT-…`
   placeholder document number). The same retry key returns the same draft.
2. **Edit draft** — `PATCH /stock/in/{id}/draft` replaces lines/header while
   `DRAFT`; `PATCH /stock/in/{id}` refuses drafts (confirmed-document edit is a
   different, posting operation).
3. **Confirm once** — `POST /stock/in/{id}/confirm` validates the period on the
   document date, allocates the final `STI-…` number, applies stock movements,
   records the payment for the paid amount, creates the supplier debt for the
   balance and stamps `CONFIRMED`/`confirmed_by` in ONE transaction. A row lock
   plus the status check make a repeated call return the already-confirmed
   document (idempotent, no double stock or payments).
4. **Cancel draft** — `POST /stock/in/{id}/cancel` with a mandatory reason,
   audited, DRAFT-only; a **confirmed** purchase is never destructively
   cancelled — corrections go through purchase returns.
5. **Purchase Report** — draft rows show document status `DRAFT`/`CANCELLED`
   (never a derived Completed/Partial), and show AP only after confirmation.
   The current Inventory form submits purchases directly; Save Draft and its
   banner are removed. Retained draft endpoints preserve historical records.
6. **Permissions** — draft save/edit/confirm/cancel all use the existing
   `stock.in` permission; a separate `stock.in.confirm` permission remains an
   approved-only option (not implemented).

### Recommended APIs (capabilities; verify actual routes)

- List purchases (paged/filterable) and read purchase detail.
- Create/update eligible draft, confirm once, cancel eligible draft.
- Get eligible return quantities and submit purchase return idempotently.
- Read linked payment rows/AP, download rendered A4 purchase PDF.
- Every mutation requires server-side permission, accounting-period guard, audit and concurrency validation.


## Accounting and Archive integration (UPDATED 2026-11)

- **The journal/GL subsystem was removed (business decision 2026-11).** Purchases, purchase returns, damages, cost adjustments and supplier settlements write only their own operational records — no journal postings. The only accounting integration left is the **closed-period guard** (`assert_period_open`): confirmed stock transactions inside a CLOSED accounting period are refused. Source-document audit remains authoritative.
- Physical FIFO batch allocation is independent of **financial inventory valuation**. Current stock aggregate carries `average_cost`; preserve moving-average valuation until an explicit approved valuation migration. A physical FIFO allocation must not silently alter COGS rules.
- **No GL opening inventory step exists** (journal subsystem removed). Physical FIFO allocation is independent of the stock aggregate's `average_cost`; preserve moving-average valuation. A physical FIFO allocation must not silently alter COGS rules.
- Product/category/brand/UOM/customer/supplier deletion from normal UI means archive/deactivate; archived master records are excluded from new selection but remain resolvable on historical purchase/sales/stock documents. Referenced product batches and movement history are never hard-deleted.
- Do not run a new independent inventory scheduler for finance reports. Use persisted business events and PostgreSQL queries; targeted Redis invalidation only.

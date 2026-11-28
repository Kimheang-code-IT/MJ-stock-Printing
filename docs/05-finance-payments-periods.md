# 05 — Finance, Payments, AR/AP, Expenses and Accounting Periods

> **DECISION 2026-11 — Accounting ledger subsystem REMOVED (business approval).**
> Journal Entries, General Ledger, Trial Balance, Balance Sheet, Cash Flow, Profit & Loss,
> Opening Balances, Chart of Accounts and Accounting Mappings were removed from the product
> together with every automatic journal hook in POS/purchases/payments/expenses.
> Migration `0045_remove_accounting_ledger` dropped `accounts`, `accounting_mappings`,
> `journal_entries`, `journal_entry_lines` and the `accounting` settings group
> (a pre-migration backup exists: `backups/pre_remove_accounting_20261127.sql`).
> **Accounting Periods is kept** — closed-period posting control remains in force for
> sales, returns, purchases, payments and expenses. Sections below that describe the
> journal/GL/cutover/activation design are historical target design and are no longer
> implemented.

## Finance navigation

Accounting Period **Create** is independently assignable as `accounting_period.create` in Roles; assignment includes the existing `report.finance` read access required by the period page. Creating an open period does not grant Settings editing or close/reopen authority. Period editing, closing and reopening continue to require `settings.update`; Administrator retains full access. The existing catalog synchronization adds the new permission without a schema migration or automatic grant to custom roles.

Old purchase edit/view/return links load their exact transaction ID, independently of the normal report's default 30-day date range, and retrieve all line pages before editing. Reading a closed document remains allowed; the server controls posting and edits. Sale/purchase edit services take the shared period timeline lock before their transaction row lock, consistent with posting and closing lock order.

Confirmed invoice/purchase edits check **both the original and proposed transaction dates**. Moving a date to today cannot bypass a closed original period, and a purchase edit without a date preserves its original date. The shared rejection returns HTTP 409 / `PERIOD_CLOSED`, identifying the blocked transaction date, period name/range and the authorized reopen/correction options. The UI uses a dedicated closed-period title, retains the entered form data and shows a read-only explanation on closed period documents. Duplicate names/overlapping ranges show field-level errors; stale close/reopen actions ask the user to refresh. Current-dated returns, payment collections and reversals still use their correction/posting date, including when their original document is in an older closed period.

The **approved Finance navigation** is Payments, Accounts Receivable, Accounts Payable, Expenses & Reports and Accounting Periods. Existing operational `payments`, `customer_debts`, `supplier_debts`, `expenses`, and `accounting_periods` remain the current working business records.

## Accounting implementation status (2026-11-27, after ledger removal)

`REMOVED` — the double-entry ledger subsystem (migration `0044_accounting_ledger`) was
withdrawn by business decision and dropped by migration `0045_remove_accounting_ledger`:
COA, mappings, journals, automatic posting for every operational event, supplier refunds,
purchase-tax treatment, opening balances, activation wizard, GL/TB/P&L/BS/Cash Flow statements.

`IMPLEMENTED` — **Accounting Periods** (`0039_accounting_periods`, kept):

- `accounting_periods` table: name, start/end dates, `OPEN|CLOSED`, closer/timestamps; overlap-guarded, unique endpoints.
- Period routes: list/create `GET/POST /admin/accounting-periods`, detail/update `GET/PATCH /admin/accounting-periods/{id}`, and `POST /{id}/close` or `/reopen`; reads need `report.finance`, writes need `settings.update`.
- `assert_period_open` guard called by sale checkout, sale returns, payment reversals, stock confirmations/returns, debt payments (AR/AP) and expense creation — a confirmed transaction dated inside a CLOSED period is refused with an actionable message and logged.
- Finance → Periods has one Create button in the page header opening the shared document page at `/finance/periods/new`; linked rows open `/finance/periods/{id}`. The search/filter/date toolbar and empty table do not duplicate Create. Authorized users edit OPEN periods; CLOSED documents are read-only. Close requires confirmation; reopen requires a nonblank reason.

Browser period lifecycle review and focused integration checks passed on 2026-11-28; broader delivery/archive scope is separate.

## Central payment engine

**Payment choices (updated 2026-11-28):** every current editable payment-method selector offers **Cash** and **Bank** only (POS, purchase entry, AR/AP individual/selected debt payments and expenses). Report method filters show the same two labels. Bank posts as existing canonical `BANK_QR`, Cash as `CASH`; no stored payment vocabulary or historical rows are migrated. Older Card/Mobile Payment/Bank Transfer/Credit records remain readable through compatibility mappings. Debt remains available through partial/zero payments and existing AR/AP workflows; Credit is no longer a selectable tender.

Shared payment UI/service for POS checkout, purchase confirmation, AR collection, AP payment, sale-return refund, purchase-return refund. **One append-only ledger** using existing `payments` records; no duplicate payment stores. Multiple method lines in one business action (Cash, Bank Transfer, configured methods), optional different currencies (USD/KHR), each line with currency, Decimal amount, exchange rate `KHR per 1 USD`, base-USD value and amount converted into original document currency. Group/transaction ID might be needed to correlate split payments: audit schema and propose minimal migration if absent. All parts commit atomically with the source action.

### Payment rules

- Positive amounts; currency and exchange-rate validation; no overpayment unless documented change handling exists.
- Backend computes `amount_in_document_currency`; never rely on user-submitted converted totals.
- USD document/paid KHR: payment KHR divided by KHR-per-USD rate, USD rounded per policy.
- KHR document/paid USD: USD payment multiplied by KHR-per-USD rate, KHR rounded per policy.
- Same-currency amounts are unchanged; retain rate snapshot for reporting.
- Mixed payments are separate immutable payment lines committed together. Reversal is a permissioned status change with reason/audit, balances recomputed atomically; no delete.
- Read-only Finance Payments page filters by date, method, source, user, customer/supplier, status, currency. Actions include view receipt and authorized reversal/correction.

## Implemented payment pipeline (updated with actual behavior)

- **Document currency is untouched.** `Payment.amount` keeps its historical meaning (amount applied in the document currency); pre-0041 rows are unchanged. The tender snapshot lives in additive columns: `document_currency`, `tendered_currency`, `tendered_amount`, plus the existing frozen `exchange_rate` (KHR per 1 USD).
- **Cross-currency conversion** is backend-computed by `app/shared/money.resolve_tender` (Decimal, ROUND_HALF_UP 2dp): USD document paid in KHR → `tendered_amount = amount × rate`; KHR document paid in USD → `tendered_amount = amount ÷ rate`. A caller may pass `tendered_amount` instead and the document amount is derived and then validated against the outstanding balance (overpayment still rejected).
- Supported on POS checkout (`payment_currency`/`tendered_amount`), purchase creation/confirmation, AR collections and AP settlements (both per-debt and party-level oldest-first allocation, which refuses mixed-currency debts).
- **Reversal** (`POST /pos/payments/{id}/reverse`, permission `payment.reverse`): reason mandatory, original row preserved and stamped (`reversed_at/by/reason`), ONE compensating negative row of the same type linked by `reversal_of_id`, outstanding balance restored in the same transaction, refused inside a closed accounting period (checked on the payment's own date) and for already-reversed or refund-type rows. Finance → Payments shows both rows and the reason, so the ledger nets to the truth without a second engine.
- Reversals are intentionally refused for `SALE_RETURN_REFUND` / `PURCHASE_RETURN_REFUND` and for fully paid purchases with no supplier debt row — those are corrected through the return workflow.

### Return reversal and Finance integration review (2026-11-28)

- Sale and purchase returns reduce open AR/AP first; the remaining sale refund or supplier return credit appears in Finance → Payments. A pure debt reduction has no cash payment row.
- Reverse Back keeps the original return and posts one linked negative refund/credit payment where applicable. Sales return reversal restores only the debt reduction (`return value − cash refund`), not the cash refund as additional customer debt; its compensating payment retains the frozen document/tender currencies, rate and negative tender amount. This fixes partially collected and fully settled debt-sale cases without rewriting historical rows.
- Payments offers direct reversal for sale, customer-debt and supplier-debt payments. Fully paid stock-in payments without linked AP are rejected on the server, since negating cash alone would leave supplier balances inconsistent. Return refunds/credits use Reverse Back on the return document; original/reversal rows remain visible in Payments.
- Central report exports include ACTIVE/REVERSED status, reversal timestamp and reason for both return datasets. General Report groups their values separately by status so reversed returns are identifiable.

## Accounts Receivable

**Current settlement display (2026-11-28):** Sales Report, sale detail/receipt and central Sales export use a shared read-only settlement projection. Paid Amount sums signed `SALE_PAYMENT` and `CUSTOMER_DEBT_PAYMENT` rows linked directly or through the invoice debt; original plus compensating reversal rows net once. Remaining uses current AR balance when present, with original header fallback only for records without a debt/payment history. Status is Paid when remaining is zero, otherwise Partial/Unpaid according to collected payments. Return credits reduce the balance without increasing cash paid. A $200 checkout deposit plus a later $1,800 collection against a $2,000 invoice therefore displays $2,000 paid, $0 remaining and Paid. Original invoice amounts and immutable payment rows are not rewritten.

AR = unpaid/partially paid sales. View by customer, invoice, due date, aging status, original document currency, paid, returned/reduced, remaining. Collect a split payment using shared editor; ledger references invoice or debt consistently. Prevent double collection/overpayment in concurrent sessions. Customer statement aggregates invoices, credits/returns, payments and remaining amount; printable PDF with explicit date range.

## Accounts Payable

AP = unpaid/partially paid purchases. View by supplier, purchase doc, due date, original document currency, outstanding; settle with shared payment editor; support supplier returns/credit adjustments consistent with policy. Supplier statement to PDF. Do not mix KHR/USD totals without conversion.

## Expenses & reports

### Report & Export Center (implemented 2026-11-27)

- **PDF paper standard (2026-11-28, follow-up):** all single-table and bundled reports are A4 portrait, with the compact invoice-style Settings letterhead and multiline description repeated on each page. All columns stay in one full-width table; measured column widths and per-cell font fitting keep headings, values and totals on one line without cutting off text. Many columns or long values use smaller type. Excel has compact header rows, skips empty identity fields and shrinks table text to its cell without wrapping. Excel types/formulas and export authorization/filter contracts are unchanged.

- Entry: **Expenses & Reports → Report & Export Center**, also available in customer/supplier history when the required report permissions are granted. Existing navigation and expense workflows remain.
- Select a saved **OPEN or CLOSED accounting period**, or a custom inclusive date range. Customer/supplier history requires a selected party. The server resolves period dates; transaction timestamps use Cambodia (`Asia/Phnom_Penh`) midnight boundaries. Exporting never closes, reopens or posts into a period.
- `POST /api/v1/export/system`: `scope` (`all|sales|purchases|receivables|payables|payments|expenses|inventory|customer|supplier`), `format` (`xlsx|pdf`), either `period_id` OR `start_date` + `end_date`, optional `customer_id`/`supplier_id` for compatible scopes. Party-filtered exports (a `customer_id`/`supplier_id` is present) may omit the period and dates entirely to cover the full history ("All dates"). One XLSX workbook or one ZIP containing A4 PDF reports downloads with one click.
- Whole-system workbook: **General Report, Sales, Sale Lines, Sales Returns, Purchases, Purchase Lines, Purchase Returns, Receivables, Payables, Payments, Expenses, Stock Movements, Customers, Suppliers, Categories, Brands, Units of Measure, Current Inventory, Product UOM Prices**. It is an operational report export, not a database backup; credentials, secrets, roles and internal settings are not included.
- Every dataset enforces its existing page permission on the server. Whole-system export requires all relevant report/stock/master-data read permissions; it fails explicitly rather than silently omitting unauthorized sheets. Customer/supplier history additionally requires the party view permission.
- All datasets are read within one PostgreSQL **REPEATABLE READ, READ ONLY** transaction. Up to 100,000 total source rows; larger exports fail with a shorter-period message, never silently truncate. No migrations or changes to posting services.
- Letterhead comes from authorized App Info settings: company name, logo, address, phone/email. Locally uploaded logos and the bundled application logo are embedded into Excel and PDF; report generation never fetches arbitrary remote URLs. PDFs embed Hanuman for Khmer and repeat the company header/table headings. XLSX has typed amounts/dates, filters, frozen headings and A4 print settings. User text is always text, never executable Excel formulas.
- The General Report uses Decimal totals separately by currency, document status and payment type. Detail-sheet amounts are not blindly summed across currencies or sheet boundaries. Purchase tax is included once per header, not repeated for each item.
- **Date/balance meaning:** sales/purchases use document date; returns use return date; payments use payment timestamp; expenses use expense date; stock movements use posting timestamp. AR/AP list documents originated in the period with **current** balances at export time. Current stock and master sheets are explicitly current reference snapshots. Historical period-end balances/stock valuation are not reconstructed by this feature.
- Existing page-table Excel/PDF downloads also use the configured company letterhead. Party history now carries the document currency and supplier totals include purchase tax.

Existing expenses kept; filter by date/category/method/currency, authorized create/update if supported; show sales, costs, cash collected, receivables, payables and expenses with honest labels. Profit summary is **operational reporting**, not full GL or audited accrual statements. Avoid treating payments received as identical to recognized sales revenue. Confirm existing definitions with business owner.

## Accounting periods (implemented)

Implemented at migration `0039_accounting_periods`. Period fields: name, `start_date`, `end_date`, `OPEN|CLOSED`, closer and timestamps. Closing blocks confirmed edits/posting. All financial events must be dated and validated against a period: sale, purchase, return, payment, reversal and expense (via `assert_period_open`). Period rules for payment against an old invoice: the payment is validated on its own (current) date while the original sale link is preserved; audit association. Reopening is an explicit privileged action with reason and audit.

Overlapping intervals are rejected by the service layer (transactional overlap check) and the table carries unique endpoint constraints. Financial truth for reporting is the operational payment/expense/sales data — there is no GL to reconcile against (removed 2026-11).

Period creation and OPEN-period edits accept `period_name`, `start_date`, `end_date`; names are trimmed/nonblank, dates must be real dates with start before end, and names/ranges cannot duplicate or overlap. Lifecycle operations use an exclusive transaction advisory lock; posting guards hold a shared lock until transaction completion, so closing waits for in-flight guarded writes. Aware timestamps are checked on their Cambodia business date. CREATE/UPDATE/CLOSE/REOPEN audit records commit with the change; reopen stores its mandatory reason. No schema migration was required.

Finance entry loading follows server pagination rather than silently stopping after 500 rows. Requests exceeding 100,000 entries fail with a shorter-range message. Sales category reporting explicitly joins products and retains manual service lines without multiplying totals.

## Financial invariants

- Receivable = sale grand total − return reductions − active applicable payments (subject to correct document debt lifecycle and settlement definitions).
- Payable = purchase amount − return reductions/credit − active relevant supplier payments.
- Posted financial snapshots are immutable; corrections/reversals are linked and auditable.
- Rounding performed with Decimal ROUND_HALF_UP at policy-defined boundaries; USD 2dp, KHR 0dp for monetary totals, FX rate precise.
- Maintain balanced reporting across mixed currencies and never mix transaction vs payment dates silently.

## Roles and separation of duties

Cashier may sell/collect based on permissions; finance user can view/settle AR/AP; admin manages periods and settings; reversal/closing requires elevated permission. Actual RBAC codes must be inspected from backend source, not invented. Log actor, date, before/after, reason and linked document.

## Acceptance tests

Full/partial/mixed-method/mixed-currency payments; same/different document currency; retry and concurrent settlement; return reduces AR/AP; payment reversal restores outstanding; closed-period rejects posting; open-period payment on old invoice behaves according to approved policy; period overlap rejected; finance ledger tallies source records without duplicates.


## Purchase Report integration

The Purchase Report page shows read-only payment allocations and outstanding AP for each purchase. New purchase initial payments originate in the Inventory purchase flow, while later AP settlements originate in Finance → Accounts Payable. Finance → Payments lists both, grouped or linked to the same purchase document. Purchase returns initiated in Purchase Report create the proper refund/credit/AP-reduction financial entries; do not create a second payment engine in reports.


# Removed target specification (historical)

The sections below were removed from this document on 2026-11-27 by business decision:

- Feature configuration / safe activation / automatic behavior (`accounting.mode` OFF/SETUP/ACTIVE, cutover, report-visibility settings)
- SETUP wizard and dependency checklist
- Chart of Accounts (Master Data)
- Accounting Mappings (Master Data)
- Journal Entries and ledger invariants + automatic GL posting table
- Opening Balances (Finance)
- Journal/GL/TB/P&L/Balance Sheet/Cash Flow page specifications
- Period-close GL reconciliation requirements
- Accounting acceptance gates (OFF/SETUP/ACTIVE)

Reasons and traceability:

- The implemented ledger (migration `0044_accounting_ledger`) was removed by migration
  `0045_remove_accounting_ledger` together with all automatic posting hooks in
  POS/purchases/payments/expenses, the `/admin/accounts`, `/admin/accounting-mappings`,
  `/admin/accounting/*` and `/admin/journal-entries` endpoints, the `account` /
  `accounting_mapping` / `journal` / `accounting` permission codes and the
  `accounting` settings group.
- Financial reporting truth remains the operational records: `payments`,
  `customer_debts`, `supplier_debts`, `expenses`, `sales`/`sale_returns` and
  `stock` transactions (Finance Report / Payments / AR / AP pages).
- The only accounting control kept is **Accounting Periods** (closed-period blocking).
- If double-entry accounting is ever revived, restore from git history and the backup
  `backups/pre_remove_accounting_20261127.sql`; do not design against the dropped tables.

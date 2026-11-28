# 06 — Master Data, Accounting Configuration, Archive and Administration

## Master Data navigation

Telegram message presentation (2026-11-28): reset, sale, purchase and daily summary trees use normal message text with a bold heading. No HTML `pre`/`code` block is emitted; user text remains escaped and product detail limits are retained.

Telegram notifications remain under Administration → Settings → Telegram. Configure the bot token (masked on reads), optional business Chat/Group ID, notification language and the four switches: Password Reset, Sale, Purchase and Daily Summary. Existing explicitly disabled settings remain disabled. Once enabled, sales (including credit/deposit checkouts) and confirmed purchases send automatically after commit; legacy draft confirmation sends once, and idempotent retries do not resend the event. Password resets send only to the requesting user's linked chat, never the business recipient list. English/Khmer trees show document/party/products/totals/time; large product lists show the first 12 lines and an omitted count while keeping full totals.

Daily Summary time accepts strict 24-hour HH:mm and uses the Localization timezone. The API checks Settings each minute and automatically reports the preceding completed local day; Redis coordinates claims and suppresses successful duplicate scans/restarts, with retry when no recipient was reached. Daily sales/purchases and outstanding debts retain separate USD/KHR buckets. Transaction notifications are best effort after commit, not a durable message outbox; a Telegram outage never rolls back a sale/purchase.

Existing five master entities: Categories, Brands, UOM, Customers, Suppliers. **Rename Setup to Master Data**. Chart of Accounts and Accounting Mappings were **removed** (business decision 2026-11, see docs/05). Keep existing CRUD endpoints and forms where suitable; standardize common tables/forms without creating one giant generic form that hides entity-specific validation.

### Categories and brands

Unique code/name, descriptive metadata, safe deletion/deactivation behavior consistent with actual foreign-key rules. **Actual schema 0043 has `status` on categories, brands, customers, suppliers, UOM, products and users**. Reuse its lifecycle where appropriate; brand `logo_object_key` is present. `ON DELETE SET NULL` removes the reference rather than blocking deletion, so enforce archive/dependency policy in the application.

### Units of Measure

Master fields: code/name/symbol/base chain, conversion factor/precision; protect cycles in UOM chain and incompatible unit conversions. Per-product allowed UOMs and prices are product configuration, not global prices. UOM select shared by POS/Purchases/Returns/Adjustments. Existing referenced UOMs cannot be freely deleted; modifications must never change frozen document conversion snapshots.

### Customers

Create/search/update customer; optional phone/address/note; seeded walk-in customer remains unique and protected. Customer detail: invoice list, returns, payment timeline, AR, aging, printable statements, A4 invoice reprint. Search by code/name/phone; server-side pagination. Prefer merge/deactivate only under explicit reviewed policy; never delete linked history. No needless duplication of Sales Report page.

### Suppliers

Create/search/update supplier, contact/company details, purchase and purchase-return history, AP aging, payments, printable supplier statement. Protect references, handle missing optional phone/contact cleanly.

## Administration navigation

Users, Roles & Permissions, Audit Logs, Document Sequences, Archive, Settings. Continue to use backend `require_permission(<code>)` and the authoritative permission registry; UI hiding alone is not security.

- **Users:** admin-managed accounts, status ACTIVE/DISABLED, password handling, session invalidation, last login. Remove unused Telegram profile controls only if integration retired and no preserved business need.
- **Roles:** CRUD policy from existing implementation; protect system roles, provide grouped module/action permissions and tests for deny cases.
- **Audit Logs:** immutable/read-only server-paged view, actor, entity, action, timestamp, correlation and before/after (redact secrets/personal data).
- **Document Sequences:** per-document unique prefixes, serial length, optional yearly reset; allocate under database lock during posting; no duplicates under concurrency. No casual reset of active sequences.
- **Settings:** company Khmer/English name/address/logo/phones, default USD/KHR conversion rate (KHR per 1 USD), invoice template/notes, print preferences, backup schedule/retention/local backup status, relevant finance defaults. Secrets shown masked and persisted securely; no hardcoded app config.
- **Letterhead details (implemented 2026-11-28):** App Info → Description is saved as `shop.description` in existing system settings. Company title and logo flow into print letterheads; configured Description is omitted on sales invoices per user follow-up. Printed address/telephone use shared code constants. The five fixed Khmer terms appear only on sales invoices, with no terms block on report PDFs, Excel or purchase documents (latest user rule, see docs/03). Existing Settings values remain stored; no table migration.
- **Statement export layout/filter follow-up (2026-11-28):** all report PDF table cells (headings, values and totals) are centered with black borders. Report subtitle/context and record count are left-aligned at 10pt; the generated timestamp is omitted from PDF metadata. Customer/supplier History exports label the party as `Customer Name` / `Supplier Name`, display `កាលបរិច្ឆេទ: Start Date - End Date`, and export the current party-scoped history after inclusive date, search and status filters. Unselected bounds derive from the exported rows; empty history uses `—`. Reversed periods show an error before export. `partyHistoryInPeriod` is shared by the table/export filtering; no database changes.
- **Maintenance actions (implemented 2026-11-28):** Settings → ⋯ exposes two destructive, `settings.update`-only, audited actions.
  - **Remove all transactions** (`POST /api/v1/settings/clear-transactions`) deletes sales, sale returns, purchase (STOCK_IN) documents/lines, purchase returns, payments, customer/supplier debts, expenses and accounting periods. Master data, users, roles, settings, audit logs, document numbering, all stock movements/balances and non-purchase inventory documents remain. Stock In / Stock Out / Damage / Opening Stock totals and costs are unchanged. Retained movement references remain visible, but removed sale invoices no longer offer a broken link.
  - **Reset all data** (`POST /api/v1/settings/reset-data`) clears products, business master data, all commerce/finance records and inventory balances/movements. Per user clarification, users, roles, permissions, Settings, audit history, issued document-number counters and backup files are preserved. Default UOMs and Walk-in Customer are recreated. Existing accounts remain valid; no Docker containers, schema, uploaded assets or backup directory is deleted.
  - Both endpoints require an exact action confirmation and a request ID. They wait for postings, block writes, create a recovery dump and compare every application table's row count after restoring it into a separate temporary database; failed verification removes no business rows. The temporary restore database is removed afterwards. Deletion and the audit result commit atomically; replaying the same request returns its recorded result instead of clearing newly posted records. Old backups are not rotated away by the maintenance backup. Dashboard caches are invalidated; login/reset tokens are kept. The two actions use the existing confirmation dialog and cannot run together from Settings. PostgreSQL clients and temporary database creation permission are prerequisites; failure is explained to the operator. Allow up to 15 minutes through API/browser/proxy timeouts for the recovery check.

## Shared UX rules

One reusable data table, one confirmation dialog family, one form field design, one permission-aware action menu, one searchable remote party selector. Consistent light/dark mode and translated labels for Khmer/English where appropriate. All settings that affect document snapshots should be recorded at transaction creation or frozen as required.

## Cleanup

Retire standalone Telegram container/UI and Google Sheets backup **only after** code and scheduled-job audit. Avoid deleting general Google connectivity unrelated to backups. Migrate sidebar labels from Customer Debt → Accounts Receivable, Supplier Debt → Accounts Payable while keeping historic data/API aliases where needed.

## Acceptance

Search/select UOM; cannot delete referenced critical records; walk-in customer exists once; customer/supplier statements reconcile; RBAC denies unauthorized endpoints; document numbering unique under concurrent posts; secret settings never leak to audit/PDF/UI; prior company invoice data preserved.


## Master Data accounting pages (REMOVED 2026-11)

- Chart of Accounts and Accounting Mappings pages, endpoints and permissions were removed with the ledger subsystem (migration `0045_remove_accounting_ledger`); see docs/05.
- Preserve old `/setup/*` deep links with tested redirects to `/master-data/*`; unchanged backend master CRUD until proven necessary.

## Archive and Restore (NEW REQUIREMENTS)

**Default action for eligible master data is Archive, not irreversible Delete.** Central page: Administration → Archive (`/administration/archive`). Include server-side search, entity type, reason, archived by/at, dependency/eligibility preview, Restore, and restricted Permanent Delete.

| Entity | Archive/restore | Permanent deletion rule |
|---|---|---|
| Products, categories, brands, UOM, customers, suppliers | Yes, preserve active FKs/history | Only after backend confirms no dependent historical/stock/accounting data and retention permits |
| COA, accounting mappings | Removed 2026-11 | Tables dropped by `0045_remove_accounting_ledger`; no entities remain |
| Users/roles | Disable/restore respecting auth and historical actor references | Normally prohibited when referenced; never erase audit identity |
| Delivery records | Cancel workflow / archive completed display where policy permits | Only empty unposted drafts without referenced events |
| Posted invoices, purchases, returns, payments | **No generic archive or restore** | Never through Archive; use cancellation, returns, corrections or reversal |
| Audit logs | Immutable read-only | No ordinary UI delete |

Implement shared archive metadata only if existing `status` is insufficient; propose `archived_at`, `archived_by`, `archive_reason` consistently while retaining historical values. Existing status fields must not conflict with `is_archived`. Normal selectors exclude archived rows; historic details can still resolve their names and original snapshots. RESTORE validates uniqueness, parents, associations and permission before reactivation. Purge requires fresh dependency scan, elevated permission, typed confirmation and audit; protect against TOCTOU races using transactions/locks and reject cascading deletion of source history. Restore must not automatically make disabled users authorized or re-enable financially invalid accounts.

Proposed API capability: module archive/restore/purge actions with typed entity allowlist and server-side permission; centralized archive list may aggregate existing tables rather than copy all entity payloads. Do not invent a generic unrestricted `DELETE /{table}/{id}` endpoint.

## Flexible feature management policy

Administration → Settings provides mode and preference controls; configuration is persisted in existing `system_settings` and audited. Independent display/report preferences are freely reversible. Delivery is **permanent** and not conditional on a global delivery setting. (The former FIFO/expiration controls were removed 2026-11 — see docs/04.) Backups remain governed by Settings → Backup.

## Updated admin/master acceptance

Archive linked product/customer → historic invoices remain readable, new selectors exclude it; restore → selectable again if valid; purge referenced item returns a clear conflict; disabled user token/session enforcement; permissions tested on direct API calls; legacy Setup links route to Master Data; Delivery navigation always present for authorized staff.

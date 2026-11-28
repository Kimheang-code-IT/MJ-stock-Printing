# 09 — Phased Implementation, Test Plan, Acceptance and Cleanup Register

> **DECISION 2026-11 — Accounting ledger features REMOVED (business approval).**
> Phase 8 (Accounting activation) and all journal/COA/mappings/cutover/GL/TB/P&L/BS/Cash Flow
> acceptance rows are **withdrawn**; the feature set was removed with migration
> `0045_remove_accounting_ledger`. Accounting Periods (closed-period blocking) remains
> in scope and is covered by `tests/modules/accounting/test_accounting_periods.py` and
> `test_closed_period_payments.py`.

## Strategy

### Manual Qty and decimal dimensions for POS/Purchase — 2026-11-28

- **AUDIT:** purchase table overwrites Qty with area and uses integer-default dimension controls; backend replaces Qty with area. The newer POS piece-count implementation also reset/derived Qty while the user typed the two dimensions.
- **IMPLEMENTED:** latest user clarification supersedes reference-only m²: both POS/Purchase bill `(Height × Width) × manual Qty × price/m²`. Purchase Qty remains independent while dimensions recalculate four-decimal area; plain count lines retain Qty × cost. Backend stores canonical billed stock quantity and per-piece area; operation responses expose derived `pieces`, with no migration. Edit/view loaders derive entered Qty from saved base quantity; reprints prefer saved line totals/base quantities. Draft confirmation uses saved billed quantities once. POS native decimal inputs accept any step and dimension edits preserve the existing piece count, including incomplete input. Shared decimal multiplication can explicitly quantize area/quantity to four places and money to two.
- **PASS:** 74 backend stock/POS tests, one additional dimensional draft-confirm/replay case, and full frontend 331 tests / 47 files including POS Qty preservation during partial/cleared dimension input. Browser against isolated review DB: purchase Height 1.2345, Width 2.5, Qty 2.5, cost 0.72 shows area 3.0863 and amount 5.56; saved base stock quantity 7.7158 and reloaded entered Qty 2.5. POS retains Qty 1 while entering 1.2345 × 0.5 and computes 0.6173 × 1 × 10 = 6.17. Screenshots `frontend/output/playwright/purchase-manual-qty-area.png` and `pos-decimal-area-qty.png`. Scoped lint and whitespace checks passed. No historical row rewrite or production deployment.

### Verify and protect Settings business-data maintenance — 2026-11-28

- **AUDIT:** original Reset API was disabled; original transaction removal zeroed stock and deleted movements. A concurrent workspace update added both actions, but it lacked backup/restore checks, write coordination/retry protection and cleared audit/number counters on reset. User clarified keeping users, roles and Settings. Keep administration/audit/issued numbering and recovery files; clear only the requested business scope.
- **IMPLEMENTED / PASS:** 17 maintenance/settings/stock-history checks cover scope, permission denial, missing/wrong confirmation, backup refusal, rollback after delete, concurrent duplicate/replayed requests, preserved stock/damage/history and a real PG16 custom dump + isolated restore with table-count comparison. Inventory retains non-purchase damage/adjustment documents as well as all movement/balance snapshots. Full business reset recreates only required default units/Walk-in. Existing audit records and numbering remain; removed source invoices no longer have a clickable stock-history link. New request/response contract and 15-minute maintenance-specific browser/proxy timeouts are documented in docs/06. Frontend nginx syntax passed in a disposable read-only configuration test container. All destructive calls targeted disposable `*_test` databases; no live reset, database migration or production restart occurred.

### Compact export letterheads and full-width single-line PDF tables — 2026-11-28

- **AUDIT / SUPERSEDED:** the preceding portrait implementation split reports with more than six columns into column groups. PDF headers reserve a separate tall logo/name area before details; Excel reserves tall rows plus empty address/phone/email fields and blank separator rows. The user now requires all report columns on the same portrait sheet width and single-line table cells.
- **IMPLEMENTED:** retain portrait A4 and every source column in one table. Use shaped text widths for column sizing, fit individual full headings/values/totals by font size, normalize PDF cell whitespace and keep vertical page breaks/repeated headers. No ellipsis or column-group pages; very wide tables necessarily have smaller type. PDF header uses a side logo and consecutive name/description/contact lines with 8mm margins. Excel reserves the left logo zone, skips empty metadata fields/blank separators, uses compact row heights and single-line shrink-to-fit table cells; raw data types/formulas remain intact. Shared browser letterheads also use compact rows with the logo spanning name/details. No financial or schema change.
- **PASS:** 18 backend export/geometry/Excel checks on isolated `mj_export_compact_review_test`, 17 frontend print checks plus artifact generator, Nuxt typecheck, scoped ESLint and whitespace checks. The system-export test now locates the first-row identity text beside the logo instead of assuming A1. Actual PDF parsing/visual inspection verified the 45-row wide report, 80-column one-table maximum, empty/bundled reports and compact browser invoice/purchase pages. Field markers and numeric totals remain present; long purchases retain every row/signature. Excel tests verify compact nonblank header rows, multiline Description, single-line fitted table styling, numeric values and SUM ranges. The optional spreadsheet preview renderer was unavailable (`artifact_session` RPC not configured), so no native Excel visual check is claimed. No deployment, database migration or live data rewrite.

### Portrait A4 for every PDF export — 2026-11-28

- **Customer/supplier confirmation:** both HistoryPanel statement buttons call the shared `/export/table` renderer; customer/supplier Export Center bundles use the same portrait renderer. Added named Customer Statement / Supplier Statement geometry cases; all six portrait cases passed and scoped Export Center lint passed. The export help explicitly says A4 portrait only, including customer and supplier reports. Uploaded attachment previews are not report exports.

- **AUDIT / PARTIAL:** invoice/purchase browser prints already use A4 and the reusable Settings letterhead including Description. Generic table/system-export PDFs switch to landscape for more than six columns. Purchase HTML inherits a fixed page height with hidden overflow; its English heading spans are inline and can overlap narrow column labels.
- **IMPLEMENTED:** all backend PDF paths use portrait A4; report letterhead/description, report title, period and metadata repeat on each page. Wide reports preserve every source column through numbered groups with a repeated first field and stable row references. No Excel, filter, permission, currency or posting changes. Browser print explicitly uses `A4 portrait`; purchase content flows across pages with a rounding allowance, stacked bilingual headings and wrapping numeric cells.
- **PASS:** 11 PostgreSQL table/system export tests on isolated `mj_pdf_portrait_review_test` / Redis DB 6; four physical PDF geometry cases (1/6/7/80 columns); 26 targeted frontend print/locale tests plus the artifact generator. Typecheck and scoped ESLint passed. Sample PDFs were parsed and visually reviewed: a 45-row wide report (6 pages), empty report, 80-column maximum (20 pages), PDF ZIP members, 2-/65-line purchases (1/3 pages), and short/multi/long invoices (1/3/7 pages). Every report page has portrait geometry, logo and description; complete field/row markers and numeric totals were checked. Long purchase retains its last line, totals and signatures. Artifacts: `output/pdf/portrait-wide-report.pdf`, `purchase-portrait-2.pdf`, `purchase-portrait-65.pdf` and local QA scripts. No live data rewrite, migration or deployment.

### Normal Telegram message text — 2026-11-28

- **IMPLEMENTED / PASS:** removed the shared tree renderer's HTML `pre` wrapper so password reset, sale, purchase and daily summary messages display as normal text without Telegram's code-block copy panel. Bold headings, tree branches, HTML escaping and message size limits remain. Nine targeted formatter/runtime tests and changed-file whitespace checks passed. No live message or deployment performed; previously sent messages retain their original presentation.

### Windows app shortcut and sign-in startup — 2026-11-28

- **AUDIT / PARTIAL:** existing Desktop shortcut opened only the default browser and did not start the stack; sign-in launcher waited for Docker but did not launch it. All four Compose services already use `restart: unless-stopped`.
- **IMPLEMENTED:** reuse the existing shared Windows helpers and installer commands. Desktop and current-user Startup shortcuts call the same hidden wait/start launcher; it starts standard-location Docker Desktop, runs Compose without rebuilding, checks its exit code and waits for readiness before opening Edge/Chrome app mode (registered-browser fallback). Existing data and Compose settings remain intact. A mutex suppresses overlapping startup attempts; startup diagnostics are retained in `%TEMP%\mj-autostart.log`. Installation and first image build remain prerequisites. No live stack restart or Windows startup registration performed during source verification.
- **VERIFICATION / LIMITED:** changed-file whitespace check passed. Automated PowerShell helper/syntax checks were blocked by lean-ctx shell policy/parser; no runtime or sign-in test is claimed. The install commands remain user-run.

### Automatic Telegram tree messages audit — 2026-11-28

- **PARTIAL:** reset delivery, post-commit sale/purchase hooks, per-event settings and an in-process daily scheduler already exist. Cards are flat text; credit sales skip sale notifications; the daily scheduler ignores daily_summary_time and scans a fixed UTC hour. Daily totals use UTC instead of local-day boundaries, fail at month end (`day+1`), include unconfirmed purchases and combine USD/KHR debt amounts.
- Plan: reuse one escaped bilingual tree renderer for reset, sale, purchase and summary; preserve private reset delivery, linked recipients/settings gates and post-commit transaction safety. Include credit sales, honor the Settings time/timezone, summarize the preceding completed local day automatically, protect daily delivery from duplicate scans and retry failed sends. Fix calendar/currency buckets without altering financial history. Verify with captured outbound messages only; no live reset codes or test business messages are sent to real Telegram chats. User confirmed the summary should use the time in Settings. No new container, schema migration or financial data rewrite.
- **IMPLEMENTED:** shared HTML/monospace tree messages, escaped user text, bilingual labels, limited product detail with omitted count/full totals, deduplicated business recipients and private reset delivery honoring its switch. Sale/purchase hooks run after commit (including credit/deposits and legacy draft confirmation); existing explicit event opt-outs remain unchanged. The Telegram tab exposes Password Reset alongside Sale/Purchase/Daily Summary and explains the local HH:mm schedule.
- **IMPLEMENTED:** minute-based Settings schedule, preceding completed local day, Redis per-report-day claim/success marker/retry, valid month/leap boundaries, timezone-based day bounds, confirmed purchase totals only and separate USD/KHR debt buckets (legacy scalar debt fields are USD-only). Existing Telegram inbound commands now run under the API scheduler with a renewable single-poller lease and configuration refresh, not a separate container. Password-reset links remain private and HTTP exception logs do not expose bot tokens.
- **PASS:** 40 backend checks for notifications, reset/linking, schedule claims/retries/time switches, poller lifecycle, currency/local leap-day totals, draft confirmation/replay and invalid schedule input. Separate existing inquiry/idempotency suite passed 17 checks after placing DB-backed cases before the suite's legacy sync cleanup fixture (a fresh database otherwise caused two teardown setup errors). Full frontend 327 tests / 46 files, Nuxt typecheck, scoped ESLint and changed-file whitespace checks passed.
- Visual review: eight canonical sample messages (four event types × English/Khmer) rendered locally with no outgoing Telegram requests. Preview `frontend/output/playwright/telegram-tree-preview.html`, screenshot `telegram-tree-preview.png`. Existing switches, bot token and recipients must be configured/enabled under Settings → Telegram after rebuilding; no production settings were changed, no live test messages sent and no migration/deployment performed.
- **PASS:** final replay/runtime suite passed 10 checks, including three additional cases proving sale/purchase idempotent retries do not resend and the installed bot library builds the expected command handlers without network access. Seven runtime cases overlap the earlier suite.

### Accounting period create permission / old-document protection audit — 2026-11-28

- **PARTIAL:** period creation is guarded by settings.update, so it cannot be assigned independently in Roles. Existing period edit/close/reopen permissions and timeline locks are implemented. Sale editing checks both original/new dates; confirmed purchase editing checks only the submitted date (or today) and replaces omitted dates with today, allowing an old closed purchase to bypass its original-period lock.
- Plan: add accounting_period.create to the synchronized catalog, role matrix and Create UI/API gate; imply the existing report.finance page access on assignment. Preserve settings.update for editing/closing/reopening. Reject confirmed purchase edits if either original/new date is closed and preserve an omitted original date. Reuse one explicit PERIOD_CLOSED error for posting/editing and period editing, with period name/range, blocked date and user guidance; surface a translated title without losing entered form data. Test independent grant/deny, old sale/purchase edits (including date changes), rollback and current-period correction flows. No schema or historical data migration.
- Additional audit: purchase document loading reused the report's implicit last-30-day window, causing old edit/view/return links to fail before reaching posting validation. Add permission-controlled exact `transaction_id` lookup to the same report endpoint, bypassing only its date window for a single document; document loaders retrieve every line before grouping, including beyond one API page. Shared timeline locks precede sale/purchase edit row locks to avoid close/post/edit lock-order cycles.
- Browser also exposed missing supplier_id in the existing purchase report contract (supplier name alone could not prefill the old purchase editor). Return the stored supplier ID with the existing read projection/schema; the frontend already maps it. No supplier relationship is changed.
- **IMPLEMENTED / PASS:** 60 backend checks across accounting lifecycle/local dates/concurrent close, create permission boundaries, old sale/purchase edits, drafts, payment reversals and opening stock. The historical lookup/report rerun passed 32 checks; two targeted supplier-read checks also passed. These suites overlap; counts are not additive. Rollback assertions preserve document/debt/stock/payment rows, both original and proposed closed dates are rejected, omitted purchase dates are retained, edit waits for the timeline before holding a document row, and current-period returns of old closed documents remain allowed.
- **PASS:** full frontend 327 tests / 46 files (including complete 501-line purchase loading, permission View/Create dependency and error guidance), Nuxt typecheck, scoped ESLint and changed-file whitespace checks. Browser on isolated `mj_period_access_review_test` / Redis DB 12: a creator-only user created a period without Settings access; old September purchase STI-000042 loaded with its supplier, saving was rejected with the named-period/range explanation and retained the unsaved note; closed period detail showed the read-only explanation and no Save action. Screenshots: `frontend/output/playwright/accounting-period-create-permission.png`, `closed-period-purchase-error.png`, `closed-period-read-only.png`. No migrations, historical row rewrites or production rebuild/restart/deployment.
- Role-matrix browser proof: **Accounting Periods → Add** (the existing Create-action label) is present, selecting it implies View and does not select Settings → Edit. Screenshot: `frontend/output/playwright/accounting-period-role-checkbox.png`.

### Return-only UI visibility audit — 2026-11-28

- **FOUND:** Sales/Purchase main reports retain fully returned documents; ordinary product stock history includes return and reversal movements. Existing return tabs, immutable movements and cumulative returned quantities already support separate visibility without deleting history.
- Plan: filter fully returned documents only in the normal report workspace (keep partial documents until fully returned); keep return tabs, linked original document views and complete exports/history intact. Add a server-side optional stock-history visibility filter, applied before pagination/counting by the UI, to omit return/reversal movements and fully returned original product lines from normal stock dialogs. Keep current stock, financial totals, refunds, debts, permissions and posted history unchanged. Verify partial/full/reversal cases and browser rendering. No migration.
- **IMPLEMENTED / PASS:** workspace visibility helper filters both Sales and Purchase main tables and their current-row exports; Return tabs and historical source collections stay intact. Stock history supports optional `hide_returns=true` for normal stock dialogs. All 324 frontend tests / 46 files, 21 backend return/history tests, Nuxt typecheck, scoped ESLint and changed-file whitespace checks passed. New backend tests cover sale/purchase partial/full returns, server counts and Reverse Back restoring the original entry while complete history retains every movement.
- Browser proof on isolated `mj_opening_stock_review_test`: fully returned INV-000013 / STI-000044 disappear from normal reports, SRT-000004 / PRT-000008 remain in Return tabs, and Stock Out history omits both the returned sale and purchase-return movement. Screenshots: `frontend/output/playwright/sales-return-only-visibility.png`, `frontend/output/playwright/stock-history-return-hidden.png`. No production data, schema, balance rewrite or deployment.

### POS return checkout polish — 2026-11-28

- **IMPLEMENTED:** removed the duplicate Return Mode badge above the checkout table; the page-level return banner still identifies the invoice. Confirm return reuses the existing undo icon. Visual-only change; return validation, restocking and payment behavior remain in the existing services.
- **PASS:** scoped ESLint, Nuxt typecheck and 49 targeted frontend tests. Browser verified exactly one Return Mode label, Confirm return enabled after entering a reason, and the undo icon present. Screenshot: `frontend/output/playwright/pos-return-clean-header.png`; no return was posted for this visual check.

### Inventory opening / damage stock audit — 2026-11-28

- **PARTIAL:** [product movement aggregates](../backend/app/modules/stock/repository.py) already expose damage quantities, but Inventory omits the column and overwrites server totals with paged movement history. **MISSING:** an editable opening stock quantity in the product document.
- Plan: add both columns and a product General tab input; record opening changes as signed, audited movements through the canonical stock mutation service. Separate opening quantities from ordinary stock-in/out totals; preserve all existing movements. Require stock.adjust, enforce open periods and serialize repeated/concurrent target updates. No schema migration or historical rewrite. Validate API, permissions, rollback and frontend mapping before delivery.
- **IMPLEMENTED / PASS:** all 61 backend stock tests (including nine opening-stock cases), full frontend 322 tests / 45 files, targeted reruns after numeric precision configuration, Nuxt typecheck, scoped ESLint and changed-file whitespace checks. An unrelated existing trailing blank line in `infrastructure/scripts/install-client.ps1` still causes the repository-wide whitespace check to fail; it was left unchanged.
- Browser on isolated `mj_opening_stock_review_test` / Redis DB 15 created opening 12.3456, reloaded and changed it to 15.5. After damage 2 and sale 1, Inventory shows Current Stock 12.5, Opening Stock 15.5, Stock Out 1, Damage Stock 2. Configured the shared numeric renderer's optional precision to prevent the default three-decimal rounding. API product POST/PATCH accepts `opening_stock`; GET/list/create/update return its aggregate. No migration, production data edit, restart or deployment.

### Settled AR still Partial in Sales Report audit — 2026-11-28

- **FOUND:** customer payment services update CustomerDebt and append immutable payments; Sales Report reads checkout-only Sale.paid_amount/debt_amount/payment_status. Thus 200 + 1800 collected against a 2000 sale still displays 200 paid / 1800 due / Partial. Receipt remaining already uses debt but its paid value remains the initial deposit. No payment deletion or replay is needed.
- Plan: derive current sale settlement from existing signed sale/debt-payment rows and authoritative current debt balances, preserving checkout snapshots and historical rows. Reuse one read projection for report/receipt, fix current status/method filtering and add partial/full/party allocation/reversal/return regression cases. No schema migration or production balance rewrite.
- **IMPLEMENTED:** [current settlement projection](../backend/app/modules/pos/settlement.py) is reused by Sales Report, invoice receipt/detail and central Sales export. Signed original/negative payment rows net reversals once; return credit is excluded from cash collected. Current method filters include later AR tenders. The frontend preserves a genuine zero paid amount instead of replacing it with total-minus-debt.
- **PASS:** all 97 backend checks across reports/accounting, AR/debt/party payments, payment reversal, returns/Reverse Back, service lines, customer transaction history and system export. Five new cases reproduced the bug before the fix and now pass for USD/KHR, individual/party collection, reversal and non-cash return credit. They also validate receipt and Excel paid/balance/status, and multiple lines do not multiply settlement values. Database: isolated `mj_sale_settlement_review_test`, Redis DB 14.
- **PASS:** full frontend suite, 320 tests / 45 files; Nuxt typecheck, scoped ESLint and whitespace checks. Browser/API proof created test invoice INV-000090: original 200 cash + later 1800 cash → Paid Amount 2000, Remaining 0, Paid. Screenshot: `frontend/output/playwright/sales-settled-paid.png`. No migrations, historical row rewrites or production rebuild/restart/deployment.

### Invoice riel conversion / fixed terms audit — 2026-11-28

- **FOUND:** USD POS forced `exchange_rate=1`; the shared invoice renderer treated it as a valid USD→KHR quote, producing 2,000៛ for $2,000. KHR invoices printed as USD also multiplied their already-KHR grand total again. Receipt/settings footer text replaced the reference note.
- Fix: request a real rate through the shared dialog before new USD checkout and snapshot it in the existing rate column; preserve known rates across currency switches. Legacy USD reprints ask for a print-only rate without rewriting history. Correct KHR basis and display the quote on paper. Use the user's exact two approved Khmer note lines in the single invoice renderer, keeping configured centered letterhead/logo/title/contact details. No hardcoded company identity or rate; no migration.
- **IMPLEMENTED / PASS:** shared invoice conversion/fixed terms, reusable `useInvoiceExchangeRate` and the existing exchange-rate dialog cover POS and Sales/customer/AR printing. Frontend: 319 tests / 45 files, Nuxt typecheck, scoped ESLint and diff whitespace checks passed. Backend: all five service-line tests passed, including saving/retrieving a USD invoice's `exchange_rate=4000` through the real receipt API on isolated `mj_invoice_rate_review_test` / Redis DB 13.
- Browser checks: USD checkout prompted for the quote; Cancel restored the enabled Submit action without posting, then confirming 4000 created test invoice INV-000005 with USD total 10 and rate 4000. Visually inspected the A4 letterhead/logo, exact Khmer note and converted total (21.50 × 4000 = 86,000៛); page geometry had no overflow. Three- and seven-page variants retained all pages without clipping signatures. Screenshot: `frontend/output/playwright/invoice-fixed-rate-note.png`. Only isolated test data changed; no production restart/deployment or historical balance rewrite.

### POS customer label / optional charge audit — 2026-11-28

- **IMPLEMENTED:** POS customer menu is populated from active Customers, refreshed on checkout and quick-create. Its translated label is merely Name. Rename to Customer Name.
- **MISSING:** optional extra-charge field on checkout. User clarified that it increases the invoice total (not a payment or prior-debt settlement). Reuse existing manual service lines for persistence, receipt, stock exclusion and returns. Keep one tagged local charge row, update/remove it from the optional field, and include it in existing subtotal/payment requests. Existing saved invoices expose the resulting service line for normal viewing/editing/returns; no schema migration or repurposing retired delivery fields.
- **FOUND / FIXED:** the current backend `CustomerOut` has no status field, so POS's strict `status === Active` check hid real customers. POS now accepts current API rows without status while excluding explicitly inactive legacy records. Browser quick-create/search selected POS Charge QA Customer successfully after the fix.
- **IMPLEMENTED / PASS:** English/Khmer Customer Name and Additional Charge labels; checkout amount field updates one local service row via `withAdditionalCharge`. Browser verified $10 + $12.50 = $22.50, replacement without duplicate rows, clearing the optional charge, customer search/selection and Bank selection. Screenshot: `frontend/output/playwright/pos-customer-additional-charge.png`. Full frontend suite: 317 tests / 45 files; Nuxt typecheck and scoped ESLint passed. All five backend service-line tests passed, including the added charge/Bank/receipt/AR/return contract test on isolated `mj_charge_contract_review_test` / Redis DB 12. Browser quick-create touched only `mj_pos_charge_review_test`. No migrations, production transactions or deployment.

### Payment method options audit — 2026-11-28

- **PARTIAL:** shared POS options and module options duplicate Cash/Card/Mobile Payment/Bank Transfer/Credit lists; debt/expense dialogs filter Credit separately. Bank is not mapped as an input label; Finance expense mapping treats Bank Transfer as OTHER. Sales/payment filters use canonical codes and may re-add historical options from table data.
- Plan: share Cash/Bank choices across editable fields and filters, map Bank to existing `BANK_QR` without a database vocabulary migration, update bank display when loading POS, and preserve historical values/debt APIs. Verify request mappings, frontend regression checks and browser selectors. Existing debt creation via partial/zero paid amounts remains.
- **IMPLEMENTED / PASS:** shared Cash/Bank options drive current selectors; Sales/Payments filters preserve canonical values with Cash/Bank labels and do not re-add legacy options. Bank maps to `BANK_QR` for sale, purchase, AR/AP and expense requests. Tests verify both Cash and Bank across all five request paths; historical compatibility mappings remain. Browser checked exactly Cash/Bank in purchase entry, POS and the Payments filter. Subsequent POS follow-up verification above supersedes the initial 315-test frontend count.

### Period header action / return-finance audit — 2026-11-28

- **IMPLEMENTED:** header creation is supplied by the shared ModulePage; [WorkspaceView](../frontend/app/components/module/WorkspaceView.vue) duplicates that action in the table toolbar. Remove only the toolbar button; keep header creation and existing AR/AP selection actions.
- Finance review plan: inspect and run sale/purchase return, return reversal, payment reversal, AR/AP debt settlement, party allocation, payment reporting, closed-period and idempotency regression suites on an isolated test database. Verify refund/credit/reversal rows flow through the existing Payments report; preserve operational records and existing permissions. No ledger/schema redesign.
- **IMPLEMENTED:** removed the period table-toolbar Create and period empty-state Create actions; page-header Create remains. Browser checks found exactly one New Accounting Period button in populated/filtered-empty views, and it opens `/finance/periods/new`. Screenshot: `frontend/output/playwright/accounting-period-header-only.png`.
- **FOUND / FIXED:** sales return reversal restored the entire return value to AR even when part/all was a cash refund. Two new scenarios reproduced $30 owed instead of $20 or $0. [POS service](../backend/app/modules/pos/service.py) now restores only the original debt reduction and copies frozen tender fields to the negative compensating refund row. No historical balances were rewritten.
- **FOUND / FIXED:** [payment reversal](../backend/app/modules/pos/reversal.py) allowed fully paid stock-in cash to be negated without linked AP to restore. The server now refuses that unsupported correction with an actionable return-workflow message. [WorkspaceView](../frontend/app/components/module/WorkspaceView.vue) only offers direct reversal for eligible sale/customer-debt/supplier-debt types; return credits/refunds remain correctable from their return document.
- **FOUND / FIXED:** central export return datasets lacked reversal metadata. [Export service](../backend/app/modules/reports/export_service.py) adds ACTIVE/REVERSED status, timestamp and reason; General Report groups reversed values separately. New sale/purchase lifecycle tests verify linked opposite payment amounts and exported reversal status.
- **PASS:** 112 backend regression tests across accounting, reports, sale/purchase returns and Reverse Back, AR/AP debt and party settlement, payment reversal, money constraints, idempotency, party history and system exports on `mj_return_finance_review_test` / Redis DB 9. After the final stock-in guard, all 15 focused payment/return reversal tests passed on `mj_return_edge_review_test` / Redis DB 10 (one additional guard scenario; 113 distinct scenarios across these runs). Full frontend suite: 313 tests / 45 files; Nuxt typecheck, scoped ESLint, whitespace checks and header-only browser checks passed. No migrations or production deployment. These executed suites cover the reviewed workflows, not every possible system feature or previously posted production correction.

### Purchase simplification / Inventory cost audit — 2026-11-28

- **IMPLEMENTED in current source:** [purchase document](../frontend/app/pages/inventory/purchases/new.vue) has no UOM selector, sends product quantity/cost/dimensions without `uom_id`, and uses direct purchase submission with an idempotency key. Save Draft and its explanatory banner are absent. Historical draft APIs and stored conversion snapshots remain for compatibility.
- **PARTIAL:** Inventory still labels its cost column Cost Price and displays a base-UOM suffix. Update the column to Cost Price / m² with the numeric cost value; verify the current purchase form and frontend checks. No quantity conversion, historical data rewrite or schema migration.
- **IMPLEMENTED / PASS:** Inventory now uses the numeric `costPrice` column and Cost Price / m² labels in English/Khmer; removed the unused `perBaseLabel` projection. Browser review verified the purchase Submit action, absence of UOM columns and draft button/banner, and the Inventory cost heading. Screenshots: `frontend/output/playwright/purchase-no-uom-no-draft.png` and `inventory-cost-per-m2.png`. All 27 targeted stock-table/repository tests passed, as did Nuxt typecheck, scoped ESLint and diff whitespace checks. No purchase was posted, no migration or deployment performed. The historical draft E2E scenario was not run and still targets the retired Save Draft UI.

### POS panel layout audit — 2026-11-28

- **Follow-up:** user revised the desktop split to 35% products / 65% cart. Changed existing flex weights to 7:13; retained three product columns and stacked mobile layout. Scoped ESLint and diff whitespace checks passed for this CSS-only follow-up; earlier browser measurements below describe the original 30/70 split.

- **PARTIAL:** [PosProductBrowser](../frontend/app/components/pos/PosProductBrowser.vue) and [PosCartPanel](../frontend/app/components/pos/PosCartPanel.vue) use 45%/55% widths plus a parent gap; the product grid grows to four columns. Service descriptions share space with empty dimension/area placeholders.
- Plan (Phase 3 UI refinement): reuse these components, allocate available desktop space 30%/70%, keep three product columns, and let service descriptions occupy the unused measurement columns. Preserve checkout calculations, permissions and mobile stacking; verify layout and run frontend checks. No backend or schema change.
- **IMPLEMENTED:** existing panel flex proportions now allocate 3:7 after the gap; the grid stays at three columns. Service rows omit unused measurement placeholders and give the description a useful minimum width. [PosProductCard](../frontend/app/components/pos/PosProductCard.vue) puts its add button below text so narrow cards retain readable names/prices.
- **PASS:** Nuxt typecheck, scoped ESLint for all three components, and browser checks at 1280×720 (70% cart ratio within 0.2%, three grid columns, service description wider than 350px) and 768×1024 (stacked equal-width panels, no viewport overflow). Added a stock item beside the service line and visually inspected both. Screenshots: `frontend/output/playwright/pos-layout-70-30.png` and `pos-layout-stacked.png`. No transaction was posted and no deployment performed.

### Finance / accounting-period creation audit — 2026-11-28

- **IMPLEMENTED:** [AccountingService](../backend/app/modules/accounting/service.py) and [period routes](../backend/app/modules/accounting/router.py) support create/list/update/close/reopen; existing Finance report, settlement, reversal and closed-period tests exist.
- **MISSING:** [period module](../frontend/app/config/stock-modules.ts) is read-only/table-only, period name is computed, no `/finance/periods/new` or detail route exists, and [entity repository](../frontend/app/repositories/http/entities.ts) has no snake_case/camelCase period projection. The shared [ModulePage/DocumentView](../frontend/app/components/module/ModulePage.vue) is the reuse target.
- **PARTIAL:** period date updates reject closed periods and date overlaps sequentially, but creation/overlap checks are not serialized; lifecycle changes lack audit entries; reopen ignores its reason. The posting guard compares UTC dates instead of Cambodia business dates.
- Plan (Phase 5 Finance): add permission-gated header/table Create actions and reusable document routes; map period requests/responses and validate form dates; secure/audit period lifecycle and concurrency; run existing Finance suites and browser checks against a dedicated test database. Preserve all posted history, existing navigation and the retired-ledger decision; no destructive migration.

### Phase 5 period creation delivery and Finance verification — 2026-11-28

- **IMPLEMENTED:** the audit gaps above are resolved through existing ModulePage/DocumentView, shared table actions, and the new reusable [AccountingPeriodActionDialog](../frontend/app/components/reports/AccountingPeriodActionDialog.vue). Routes `/finance/periods/new` and `/finance/periods/{id}` support authorized creation and OPEN-period editing; CLOSED details are read-only. Entity adapters map backend period fields and allowlist editable request fields.
- Backend [period service](../backend/app/modules/accounting/service.py), schemas and router add detail reads, typed date/name validation, atomic lifecycle audit records, mandatory reopen reasons, serialized overlap checks and shared/exclusive posting-close locks. Contracts and permissions are documented in docs/05. No migrations, production writes, container restart or deployment.
- Finance review also fixed first-500-row truncation in the HTTP Finance repository and a sales category product join/count discrepancy in [report service](../backend/app/modules/reports/service.py).
- **PASS:** 76 backend tests across accounting, Finance reports, customer/supplier transactions, payment reversal, financial constraints, idempotency and system export. New [period document tests](../backend/tests/modules/accounting/test_period_document.py) cover API lifecycle/audit, malformed dates, permissions, concurrent overlap, Cambodia midnight boundaries and close waiting for an in-flight guarded transaction. Tests use isolated `mj_finance_review_test` PostgreSQL and Redis DB 8.
- **PASS:** full frontend suite, **313 tests / 45 files**, Nuxt typecheck and scoped ESLint. Browser review checked both Create entry points, defaults, invalid-date inline error, valid save/list projection, close confirmation, CLOSED read-only detail, required reopen reason and successful reopening. Payments, AR, AP and Expenses & Reports pages rendered. Screenshots are under `frontend/output/playwright/accounting-period*.png` and `finance-*.png`.
- Scope: these are the executed Finance regression checks, not a claim that every system feature or production deployment was tested. The earlier print follow-up role-matrix failure no longer reproduces in the current full frontend suite.

### Invoice and export audit — 2026-11-27 (Phase 5 reporting)

- **IMPLEMENTED:** POS, Sales Report, customer history and AR use [invoice.ts](../frontend/app/utils/print/invoice.ts) through [useSaleInvoicePrint](../frontend/app/composables/common/useSaleInvoicePrint.ts). Preserve this single A4 renderer and browser Save as PDF.
- **PARTIAL:** invoice sections exist, but header proportions, bilingual metadata and summary styling differ from [invoice.png](../invoice.png). Refine the shared renderer; company identity stays in Settings.
- **PARTIAL:** [party HistoryPanel](../frontend/app/components/party/HistoryPanel.vue) exports filtered history; [export/table](../backend/app/api/v1/export.py) has a plain company string, no configured letterhead. Existing numeric totals can mix currencies.
- **MISSING:** one central, permission-checked export of operational reports by saved accounting period/custom dates, with complete pagination and customer/supplier scope.
- **CONFLICT:** older docs request a backend invoice PDF while docs/02 and current code use browser HTML/A4. Keep the working browser invoice pipeline; report PDFs reuse existing fpdf2/embedded Hanuman.
- **IMPLEMENTED baseline:** Nuxt 4/Vue 3/Nuxt UI 4; FastAPI 0.115/SQLAlchemy 2; four Compose services; local bind storage; accounting-period model only, no GL. Snapshot says 30 tables while source contains later service-line migrations. No schema changes required here.

Plan: unify document letterhead and invoice styling; add read-only server report export with period/party filters; expose center inside Expenses & Reports; verify typed XLSX/PDF, boundary dates, permissions, formulas and shared invoice output. No posting service, migration, history or navigation removal.

### Phase 5 reporting delivery and verification — 2026-11-27

- Changed backend: [export routes](../backend/app/api/v1/export.py), [report export service](../backend/app/modules/reports/export_service.py), [letterhead](../backend/app/shared/export/letterhead.py), [renderers](../backend/app/shared/export/render.py), bundled `backend/app/assets/logo.png`; customer history currency in [setup service](../backend/app/modules/setups/service.py), supplier history currency/tax in [stock service](../backend/app/modules/stock/service.py). File rendering uses the worker thread pool after releasing the report snapshot transaction.
- Changed frontend: [ExportCenter](../frontend/app/components/reports/ExportCenter.vue), Finance Reports and party HistoryPanel launchers; [download helper](../frontend/app/utils/export/table.ts); shared [letterhead](../frontend/app/utils/print/letterhead.ts), invoice/purchase renderers and A4 CSS; POS saved-receipt print input; party history currency projection. Existing Nuxt UI dialog, selects, date-range picker, repositories, permissions and browser print wrapper are reused.
- Contracts: `POST /export/system` is additive; `/export/table` now uses configured branding. See docs/05 for fields, scopes, date semantics and the 19-sheet inventory. No Alembic migration, live database writes, removed route or destructive operation. Production containers were not rebuilt/restarted for this work.
- **PASS:** 11 backend export tests (`tests/api/test_system_export.py` + `test_export.py`) on a dedicated `mj_export_review_test` database: date boundaries, closed periods, customer/supplier scoping, header tax once, missing permissions, row-limit failure, simultaneous exports, no mutation of fixture invoices, logo embedding, formula-injection resistance and real PDF/XLSX output.
- **PASS:** complete frontend Vitest suite, **311 tests / 45 files**; Nuxt typecheck; scoped ESLint; production `pnpm build` (Nuxt static generation). Build emits existing Nitro dependency warnings but exits successfully.
- **PASS:** real browser selected a CLOSED accounting period in Export Center and downloaded the whole-system XLSX with one click. Inspected the dialog, A4 invoice and embedded-font Khmer report. Printed one-, three- and six-page invoice PDFs; long-description page geometry reports no clipping, totals/signatures appear on the final page and headers repeat. Visual artifacts live under `frontend/output/playwright/` for local review.
- Limits: 100,000 source rows per central export; use a shorter period when exceeded. PDF bundles contain individual reports in a ZIP. AR/AP/current stock/master data have the explicit current-state meanings in docs/05; this does not reconstruct historical closing balances or restore the removed GL.

### Shared print layout follow-up — 2026-11-28

- Reused/refined print `html.ts`, `letterhead.ts`, invoice/purchase renderers and existing POS/reprint/purchase branding adapters. Amount boxes span Unit Price + Amount; title and description are horizontally centered, with logo/title vertically aligned. PDF and Excel report letterheads follow the centered layout too.
- Connected the existing Description form field through administration `SETTING_GROUPS`, App Info read/write projection and all print inputs; Address is a multiline textarea. `Letterhead.description` supplies report exports. No migration, business transaction rewrite, permission-catalog edit or deployment.
- **PASS:** 22 focused frontend print tests, Nuxt typecheck, scoped ESLint, and browser geometry: amount box vs combined columns differs by only 0.21 CSS px due to collapsed borders; right edges align exactly, title center differs by less than 0.01 px, logo/title vertical centers align exactly. Longer descriptions render across seven A4 invoice pages without clipping; final totals/signatures were visually inspected.
- Full frontend suite: **310 pass / 1 fail**. `tests/role-matrix.spec.ts` reports missing `pos.return_reverse` and `stock.return_reverse` entries. These permission files were not edited by this print-layout follow-up; the mismatch remains outside this scope.
- **PASS:** 12 backend checks covering App Info Description/address save/read/reset plus the existing XLSX/PDF and system-export integration tests on the dedicated `mj_export_review_test` database.

Implement in small reviewed phases, never a broad rebuild. Baseline current behavior, DB counts, endpoints, redirects, and UI screenshots. Fix source discrepancies before destructive edits. Each phase includes design, implementation, targeted tests, migration/rollback impact and documentation updates.

## Phases (recommended order)

| Phase | Scope | Exit gate |
|---|---|---|
| 0 Discovery | Inspect repository, routes, UI inventory, models/migrations, Compose, tests; discrepancy report | Evidence-linked inventory; business-rule decisions listed |
| 1 Safety foundation | Resolve UOM/stock/FX/payment/period invariants; verified backups; concurrency tests | Snapshot equations, isolation and rollback tested |
| 2 Reusable frontend | Common Nuxt UI fields, UOM selector, DataTable, payment editor, print wrapper | Three pilot pages integrated with no regression |
| 3 POS + Sales | Mixed stock/service cart, eligible invoice correction, Sales Report returns, A4 invoice | Checkout/return/reprint tests pass |
| 4 Inventory + Purchase Report | Inventory creates purchases/receipts and adjusts stock; **Purchase Report manages history, returns, detail, payments and A4 purchase PDFs**; multi-UOM; no new expiry | Stock balances reconcile; separate purchase report works; old returns route redirects safely |
| 5 Finance + master/admin | Existing Payments, AR, AP, Expenses & Reports and periods; rename Setup → Master Data, add archive. Accounting ledger features were **removed** (2026-11) | Period close/reopen + closed-period blocking tests pass; existing business workflows unchanged |
| 6 Infrastructure/cleanup | Four Compose services, Redis, local bind-mounted backup, remove dead UI/code | Restore drill + LAN/security/performance checks |
| 7 ~~Permanent Delivery~~ | **WITHDRAWN 2026-11** — the Delivery module was removed (backend tables already dropped by `0038_remove_delivery_notes`; POS delivery fee removed 2026-11) | No delivery navigation or workflows exist |
| 8 ~~Accounting activation~~ | **WITHDRAWN 2026-11** — COA, mappings, journal engine, opening balances, GL/TB, P&L/BS/Cash Flow were removed by business decision (migration `0045_remove_accounting_ledger`) | Only Accounting Periods remains (see Phase 5) |
| 9 Archive/Restore | Master Data/status-based archive, centralized Admin Archive, permissioned restore and restricted purge | Historical FK/financial integrity preserved; direct API authorization tested |

Phases may overlap only when risk is managed; do not postpone tested backups until after potentially destructive data migrations. Avoid promising unrealistic completion dates without a repository effort estimate.

## Manual test matrix

| Scenario | Expected outcome |
|---|---|
| Sale stock+service | One invoice; stock decremented only for stock |
| Multi-UOM purchase/sale | Base stock correct and frozen factor visible on history |
| Two cashiers sell last item | No negative stock/double sale |
| Checkout retry/network timeout | No duplicate invoice/payment |
| Split cash+bank, USD+KHR | Correct document currency allocation, no roundoff debt leak |
| Customer AR partial payment | AR balance decreases once and history matches Finance |
| Supplier AP mixed payment | AP balance decreases once, source purchase linked |
| Full/partial sale return | No excess return; stock/refund/AR proper |
| Purchase return from Purchase Report | Original supplier purchase linked; stock and AP correct; A4 return PDF available |
| Invoice POS edit route | Draft same-ID update or approved posted correction, never silent overwrite |
| Closed-period mutation | Rejected with actionable message and logged |
| Customer history print | Correct filtered invoices/payments/returns and A4 PDF |
| A4 invoice >1 page | Repeated header, signature/total properly placed; Khmer correct |
| User permission denied | No unauthorized server action via crafted request |
| Redis down | Transactions remain correct, degraded cache behavior explicit |
| Backup folder unwritable | Backup failure recorded; successful sales remain committed |
| Restart containers | DB/media persistent; scheduler not duplicated |
| Old menu URLs | Redirect to correct tab with preserved context where safe |
| Dark/light and keyboard | Navigable, table/footer usable and clear focus |

## Automation

Backend: inspect and run existing pytest suite (agent note suggests `python -m pytest tests -q` with Postgres/Redis test services); prioritize targeted integration/unit tests for Decimal, stock, settlement, period, permission, API errors; use separate test DB. Frontend: existing build/typecheck/lint/unit tests and a small E2E set for POS, Purchase, Returns, AR/AP, A4 printing. Do not introduce all test tools if current stack already covers them. PDF snapshot/layout tests with Khmer text as feasible. Test concurrency explicitly using parallel requests and database assertions.

## Acceptance criteria

- Navigation exactly matches approved labels/grouping, including **top-level Purchase Report**. No redundant standalone return or new-purchase sidebar items.
- All operational features still accessible via appropriate workspace, old links migrated.
- No duplicate business source of truth; shared UOM and payment engine reused across pages.
- Invoice edit of eligible document opens POS with existing ID and preserves financial history.
- Inventory creates purchases using selected UOM and split payments; **Purchase Report handles purchase history/returns/A4 PDF**, no new expired-product workflow.
- Payments centrally visible; AR/AP labels correct; accounting periods block invalid actions.
- Customers and suppliers have complete statements/PDF; sales official A4 invoice bilingual, balances numerically correct.
- Nuxt UI components are reusable and responsive; tables have sticky header, independently scrolling rows and visible pagination footer.
- Four-container local Docker deployment, local bind-mounted backup with tested isolated restore, no required Telegram container or Sheets backup.
- All modified APIs documented against actual implementation, permission tested, no data loss, and live migration requires approval.

## Cleanup register template

| File/route/service | Current consumers | Proposed replacement | Migration/test proof | Safe to remove? | Rollback |
|---|---|---|---|---|---|
| Example: Sales Return sidebar link | Old navigation | Sales Report → Return action | E2E + redirect | Only menu item after parity | Restore link |

Keep register in phase report or existing issue tracker; do not create additional Markdown files if the **10-file** pack is the required cap. 'Clear unused code' means remove **proven** dead code, not delete untested database entities or payments history.

## Final OpenCode reporting format

1. Phase and scope.
2. Current-code evidence and reused components.
3. Files created/modified/removed and redirects.
4. API/database migrations, data safety and rollback.
5. Tests run, actual results (pass/fail/not run) and concurrency/PDF checks.
6. Remaining risks, business approvals and next phase.


## Purchase Report dedicated acceptance cases

1. Confirm purchase in Inventory → the same purchase appears once in Purchase Report, matching supplier, UOM, totals, payment and AP.
2. Purchase Report → View → Download/Print generates Khmer/English A4 with correct quantities, prices and historical exchange rate.
3. Purchase Report → Return Items supports a partial return, blocks over-return and records eligible refund/AP effect exactly once.
4. Purchase Report → Edit Draft navigates to Inventory with original draft ID; confirmed/closed purchase cannot be silently edited.
5. Purchase Report filters, sticky table header, scrollable body, pagination footer and row actions work in light/dark mode.
6. Old `/reports/purchase-returns` links land in the Purchase Report return context without leaking permissions or losing document context.
7. Purchase Report does not implement a separate payment ledger; all tenders reconcile against Finance → Payments.


## New mandatory acceptance matrix — Master Data, Archive (PLANNED)

> **Removed/withdrawn 2026-11 (business decision):** the Flexible Accounting scenarios
> (`accounting.mode` OFF/SETUP/ACTIVE, COA, mappings, journals, opening balances,
> GL/TB/P&L/BS/Cash Flow) and the **Delivery** scenarios (module removed; POS
> delivery fee removed) are withdrawn. Only the closed-period scenario remains
> in force.

| Scenario | Expected outcome |
|---|---|
| Archive referenced product/customer | Removed from new selectors, historical invoice and debt detail preserved, restore works |
| Purge referenced/posted entity | Rejected with 409 and reason, including direct API calls and concurrent operations |
| Confirmed financial action in closed period | Denied with actionable message (sale, return, purchase confirm/return, debt payment, expense); reopen restores the flow (`test_accounting_periods.py`, `test_closed_period_payments.py`) |
| Multiuser concurrency | No duplicate document numbers or archive/purge races |

## Revised delivery and rollout guidance

- Existing deployed functions and schema `0048_sale_service_lines` are the **baseline**; the removed accounting ledger, batch/FIFO/expiry subsystem and Delivery module are history, and the archive/restore metadata is **proposed only** until repository migrations and tests prove implementation.
- Implement finance/ops by separately verifiable milestones: (A) dependency/schema audit; (B) archive/restore; (C) UI/export; order may shift if tests require. **Accounting ledger and Delivery milestones are withdrawn.**
- Each milestone: affected docs updated, additive Alembic plan, backup/isolated-restore proof, atomicity/idempotency tests, RBAC test and UI screenshots. Preserve the documented 10-file doc cap (nine numbered Markdown files plus root `AGENTS.md`); `schema.sql` is separate a read-only reference, not a design instruction.
- No automatic delete, truncate, backfill, auto-activation or financial schema reset. Separate actual implementation state from plans in reports.

## Static letterhead and terms follow-up — 2026-11-28

- **Statement styling/period follow-up PASS:** black report table borders and centered cells, larger left-aligned customer/date/count metadata, inclusive customer/supplier history period filtering with reversed-range guard. Verified 22 backend export tests, 18 frontend party/print tests, scoped ESLint and Nuxt typecheck. Rendered/visually reviewed a seven-column customer statement; PDF vector inspection confirms black strokes and all values retained. Broad empty/wide/bundle PDF samples also pass. No migrations or stored-data edits.

- **Latest export follow-up PASS:** fixed invoice terms now appear only on sales invoices; generic PDF/Excel and purchase output omit them. Report company title/details are centered on the physical A4 page with symmetric logo reserves. Sources: shared `export/render.py` and purchase renderer; no migration. Verified 21 backend export tests (including geometric center and absence-of-terms regression checks), 19 frontend print tests, scoped ESLint, PDF rendering of five empty/wide/bundled samples, and visual inspection of the centered customer history PDF. This supersedes the earlier all-document notes implementation below.

- **Checkout/logo follow-up PASS:** reproduced the screenshot's `Paid = 0` 422 before the schema fix, then ran all 114 POS backend tests successfully on isolated `mj_zero_checkout_review_test`. New Cash/Bank cases verify the $25,051 dimensional/service sale, unpaid receivable, retry without duplicate stock movement, later full settlement, and rejected walk-in/negative-paid requests. Twenty focused frontend print tests and scoped ESLint passed; browser/PDF visual review confirms the invoice logo is 20% larger without clipping the one-page portrait A4 form. No migration or production-data changes.

- **IMPLEMENTED:** user-approved exact Khmer/English #168 address, four telephone numbers and five Khmer bullet terms shared across invoice/purchase print and report PDF/Excel. Sources: `frontend/app/utils/print/brand.ts`, `backend/app/shared/export/letterhead.py`, shared renderers. This explicit request supersedes the configurable-contact and two-term requirements. Title/logo/service description remain Settings-driven. No migration or stored-data edits.
- **PASS:** 20 backend export tests; 20 focused frontend branding/print tests; Nuxt typecheck and scoped ESLint. Browser-generated short/long sale and purchase samples preserve rows/totals/signatures on portrait A4; backend report samples cover empty, wide, 80-column and bundled reports. PDF rendering and visual inspection verify the static contacts and five notes. Excel tests verify fixed terms remain outside filters and SUM formulas.

# 01 — Product Requirements, Navigation, Routes and User Journeys

> **DECISION 2026-11 — Accounting ledger features REMOVED (business approval).**
> Journal Entries, General Ledger, Trial Balance, Profit & Loss, Balance Sheet, Cash Flow,
> Opening Balances (Finance) and Chart of Accounts / Accounting Mappings (Master Data) are
> removed from the navigation and the codebase. The FINANCE group is Payments, Accounts
> Receivable, Accounts Payable, Expenses & Reports, Accounting Periods. Removed
> `/finance/*` deep links redirect to `/finance/reports` (see
> `frontend/app/middleware/legacy-routes.global.ts`).

## Product objective

MJ Printing is a local-first point-of-sale and stock management application for a printing business. It sells inventory items and printing/design services in **one POS**, uses UOM master data in purchasing and sales, records single-tender payments in the document currency, preserves history, and generates Khmer/English A4 invoices. Multiple authenticated users on the same private LAN can use it concurrently.

## Approved sidebar — exact conceptual grouping

```text
MJ Printing
├── Dashboard
├── POS
├── Inventory
├── Sales Report
├── Purchase Report
├── Finance
│   ├── Payments
│   ├── Accounts Receivable
│   ├── Accounts Payable
│   ├── Expenses & Reports
│   └── Accounting Periods
├── Master Data
│   ├── Categories
│   ├── Brands
│   ├── Units of Measure (UOM)
│   ├── Customers
│   └── Suppliers
└── Administration
    ├── Users
    ├── Roles & Permissions
    ├── Audit Logs
    ├── Document Sequences
    ├── Archive
    └── Settings
```

> **DECISION 2026-11 — POS Delivery REMOVED (business approval).** The Delivery
> navigation entry, the `DEL-*` delivery-note module (backend tables dropped by
> migration `0038_remove_delivery_notes`) and the POS delivery-fee dialog are
> removed. `sales.delivery_price` remains as historical data only.

Delivery is **removed**; Finance is a non-clickable group with 5 children (Payments, Accounts Receivable, Accounts Payable, Expenses & Reports, Accounting Periods); Master Data replaces Setup. Administration includes Archive. Accounting **Periods** is configuration-driven and closed periods block confirmed posting; there is no journal/GL subsystem (business decision 2026-11). Preserve sale/purchase boundaries: no standalone return, new purchase, customer debt, supplier debt or backup sidebar items.

## Proposed Nuxt routes (verify existing implementation before changing)

| Navigation or view | Proposed canonical URL | Origin / workflow |
|---|---|---|
| Dashboard | `/` | Existing dashboard |
| POS new sale | `/pos` | Existing POS |
| POS edit eligible invoice | `/pos?invoice=<id>&mode=edit` | Launched from Sales Report; guard by state/permission |
| Inventory | `/inventory` | Products / New Purchase / Adjustments tabs; currently `/stock/products` for products |
| Sales Report | `/reports/sales` | Existing sales report with invoice & sales-return actions |
| Purchase Report | `/reports/purchases` | Existing purchase report becomes the purchase-history hub; purchase return actions belong here |
| Finance Payments | `/finance/payments` | Payment ledger |
| Accounts Receivable | `/finance/receivables` | Previously `/reports/customer-debts` |
| Accounts Payable | `/finance/payables` | Previously `/reports/supplier-debts` |
| Expenses & Reports | `/finance/reports` | Operational finance report + expense entry; Finance sidebar item |
| Accounting Periods | `/finance/periods` | Previously `/reports/accounting-periods` |
| Master Data | `/master-data` or first child | Rename old Setup |
| Master Data Categories | `/master-data/categories` | Existing |
| Master Data Brands | `/master-data/brands` | Existing |
| Master Data UOM | `/master-data/uoms` | Existing |
| Master Data Customers | `/master-data/customers` | Existing |
| Master Data Suppliers | `/master-data/suppliers` | Existing |
| Administration Archive | `/administration/archive` | Central archived-record manager |
| Administration Users | `/administration/users` | Existing |
| Administration Roles | `/administration/roles` | Existing |
| Administration Audit | `/administration/audit-logs` | Existing |
| Administration Sequences | `/administration/document-sequences` | Existing |
| Administration Settings | `/administration/settings` | Existing |

All new `/finance/...`, `/master-data/...` and `/delivery` paths are **proposals**, not confirmed existing URLs. Prefer preserving working URLs or redirects if moving them has little benefit. Old `/reports/sales-returns` and `/reports/purchase-returns` should redirect to Sales Report and Purchase Report return contexts after parity and access-control checks. **Keep `/reports/purchases` as the canonical Purchase Report route** unless repository evidence requires an equivalent stable route. Avoid redirect loops and preserve relevant query parameters.

## Page-level scope

- **Dashboard:** today/date-range sales, money received, expenses, outstanding AR/AP separately, stock health; source-backed calculations and clear time/currency labels.
- **POS:** unified stock and service cart, dynamic UOM selection, area/count/job pricing, customers, single-tender payment, saved invoice, bilingual A4 print, eligible edit mode.
- **Inventory:** products + services catalog, **create/edit eligible purchase drafts**, receiving/confirm, stock adjustments/damage. Inventory is the operational purchase-entry page. (Batch/FIFO/expiration features were removed 2026-11.)
- **Sales Report:** invoice search, details, eligible edit navigation to POS, full/partial return, payment state, A4 reprint, PDF, sales history.
- **Purchase Report:** purchase search and history, confirmed purchase details, full/partial purchase return, AP/payment visibility, A4 purchase document PDF/print, and eligible purchase draft edit through Inventory.
- **Finance group:** 5 entries — Payments, Accounts Receivable, Accounts Payable, Expenses & Reports and Accounting Periods. There is no journal/GL subsystem (removed 2026-11); see docs/05.
- **Master Data:** shared categories, brands, UOMs, customers, suppliers. Customer detail has transactions/statement/PDF.
- **Administration:** users, RBAC, audit, sequences, Archive, business/print/exchange-rate/settings and backup management (within Settings).

## User journeys

1. Cashier creates invoice: POS → choose customer or walk-in → stock/service lines and UOM → totals → single tender payment → atomic sale → A4 invoice → Sales Report history.
2. Cashier corrects draft: Sales Report → select editable invoice → POS loads existing record → validate → update same ID → audit → reprint. For posted/paid/returned/closed invoices: correction or reversal flow, not unsafe overwrite.
3. Sales return: Sales Report → select original invoice → remaining eligible lines/quantities → cash refund and/or AR reduction → stock restock decision → return document → original invoice linked.
4. Purchase: Inventory → New Purchase → supplier → items + purchase UOMs/costs → single payment → confirm → atomic stock increment/AP creation → **Purchase Report history**.
5. Purchase return: **Purchase Report** → original confirmed stock-in → eligible quantities → stock out → supplier refund/AP reduction/credit → traceability and return A4 PDF.
6. Customer statement: Master Data Customers → details → sales, returns, receipts, debt → date filter → bilingual PDF.
7. Finance follow-up: AR/AP → select outstanding document → apply single-tender payment → ledger and balances update → printable receipt.

## UX consistency and success metrics

- A user reaches any frequent operational task in no more than 2–3 obvious navigation actions; do not create empty placeholder pages.
- Clear action names: New Sale, View Invoice, Edit Draft, Return Items, Collect Payment, Reprint, New Purchase, Return Purchase, Print Purchase, View Purchase.
- All pages respect permissions; unauthorized actions are absent/disabled and always blocked by backend.
- Accessibility: keyboard-first POS, visible focus, input labels, Khmer text rendering, responsive dialogs; mobile support for read-only/management where feasible, desktop-first checkout.
- When consolidating routes, compare old/new permissions and reports before removal.


## Canonical page ownership (approved)

| Operation | Entry page | History/print page | Financial settlement |
|---|---|---|---|
| New sale | POS | Sales Report | Finance → Payments / AR |
| Sale return | Sales Report → original invoice | Sales Report | Finance → Payments / AR |
| New purchase and receipt | Inventory → New Purchase | Purchase Report | Finance → Payments / AP |
| Purchase return | Purchase Report → original purchase | Purchase Report | Finance → Payments / AP |
| Stock adjustment or damage | Inventory | Inventory and relevant reports | Finance reporting as applicable |
| Customer/supplier records | Master Data | Customer/supplier detail history | Finance AR/AP |

**Do not mistake fewer sidebar links for fewer capabilities.** Keep backend routes and services where still used; remove/redirect only redundant UI entries after migration and tests.


## Navigation and feature availability policy (NEW DESIGN — not claimed implemented)

- Accounting scope (business decision 2026-11): **Accounting Periods only**. Closed periods block confirmed sales/returns/purchases/payments/expenses; there is no `accounting.mode` activation workflow, no COA/mappings and no automatic journal posting. Delivery is **removed** (2026-11) — no delivery navigation or workflows.
- Keep existing operational Finance Payments, AR, AP, Expenses & Reports and periods available. Retain expense entry functionality; do not delete it.
- Archive is centralized under Administration, with module-specific archive controls. Transactional posted documents use cancel/reverse/return, not arbitrary soft delete.
- Preserve old `/setup/*` and `/finance/reports` deep links with redirects only after equivalent functionality exists. Removed accounting page paths (`/finance/journal-entries`, `/finance/general-ledger`, `/finance/trial-balance`, `/finance/profit-loss`, `/finance/balance-sheet`, `/finance/cash-flow`, `/finance/opening-balances`) redirect to `/finance/reports` via `frontend/app/middleware/legacy-routes.global.ts`.

## Additional user journeys

8. Archive: module list → Archive (not hard delete) → Administration Archive → filter/search → Restore; permanent delete only with permission, dependency validation and retention approval.

# 02 — Nuxt UI Design System and Component Reuse

## Stack principles

This is a **Nuxt + Nuxt UI / Vue** application, not React. Inspect current versions and UI patterns. Prefer Nuxt UI primitives (`UButton`, `UInput`, `USelect`/`USelectMenu`, `UForm`, `UModal`, `UTable`, `UTabs`, `UBadge`, `UPagination`, `UCard`, notifications) and existing wrappers. Integrate Vue-targeted TanStack packages only where actual requirements justify them. Avoid migrating all forms to TanStack Form without clear benefit; Nuxt UI Form + Zod may be enough.

## Existing-component audit

Generate a component inventory table with: component path, used-by routes, props/events, API coupling, duplication candidates, decision `KEEP|REFACTOR|MERGE|DEPRECATE`, test coverage. Do not mass rename all components. The desired reusable structure is a **logical organization**, not an unconditional file move:

```text
app/components/
  layout/            AppSidebar, AppHeader, Breadcrumbs, PageHeader
  data/              DataTable, TableToolbar, TablePagination, EmptyState
  fields/            AppTextField, AmountInput, QuantityInput, UomSelect,
                     ProductSelect, PartySelect, CurrencySelect, DateRange
  payments/          SplitPaymentEditor, PaymentSummary, PaymentHistory
  pos/               PosProductPicker, PosCartLine, DimensionFields,
                     PosTotals, InvoicePaymentPanel
  inventory/         PurchaseLineEditor, StockBalanceBadge, ReturnLineEditor
  documents/         PrintToolbar, PdfDownload (invoice preview removed 2026-11 —
                     printing goes straight to the browser print dialog)
  feedback/          ConfirmDialog, FormErrors, LoadingState
app/composables/     useApi, useUom, useCurrency, usePosCart, usePermissions, usePrint
app/utils/           decimal-safe display utilities, date/locale formatting
```

## Component contracts (requirements)

| Reusable unit | Responsibilities and constraints |
|---|---|
| `AppDataTable` | Common column styles, responsive horizontal scroll, independently scrolling body, sticky header, footer with pagination visible, server paging/sort/filter, row actions, selection; preserve focus and semantics. |
| `AppFormField` | Consistent width/height, labels, optional/required status, help text, one error at a time close to field, accessible state. |
| `UomSelect` | Load allowed UOMs for selected product; display symbol/pack equivalence; only allow compatible units; disabled/reset behavior when product changes; loading/empty errors. |
| `QuantityInput` | Decimal precision per UOM, positive/zero validation depending operation, keyboard-friendly, no float-based stock arithmetic. |
| `DimensionFields` | Height/width with unit, area display, quantity/copies, exact pricing meaning; no silent double multiplication. |
| `MoneyInput` and `CurrencyDisplay` | USD 2dp, KHR 0dp for document total under current business rule; use localization and avoid doing final settlement math client-side. |
| `SplitPaymentEditor` | Add/remove lines, method/currency/amount/rate, live preview, validation against outstanding and change due; backend authoritative. |
| `PartySelect` | Customer/supplier remote search, create action only with permission, walk-in support where valid. |
| `DocumentPrint` | A4 preview/download/print with fetch status, proper PDF filename, retry and reprint. |
| `EntityDetailDrawer` | Common read-only details and audit events; consistent action placement and permissions. |

## State placement

- **Server state:** use Nuxt `useFetch`/`useAsyncData` where already effective or `@tanstack/vue-query` for highly interactive authenticated views requiring mutation/invalidation; do not stack two independent caches for the same request.
- **Global client-only UI:** composables or Pinia if existing project already has it; preserve POS cart only in controlled local state and avoid treating browser state as saved invoice.
- **Forms:** Nuxt UI Form + Zod/Pydantic parity; optionally `@tanstack/vue-form` for complex dynamic line forms after a proof-of-concept.
- **Tables:** Nuxt UI Table's capabilities first; use TanStack Vue Table core for advanced controlled sorting/filtering/selection. Virtualize only measured large datasets.
- **Authoritative calculations:** FastAPI Decimal services, not JavaScript floats. Frontend previews are provisional.

## Table behavior specification

Use a single consistent table system for Sales, Products, Purchases, Returns, Payments, AR, AP, Expenses, Audit Logs and Master Data. Header sticks **inside the table scroll viewport**; rows scroll; pagination/footer stays outside row viewport at bottom. Support loading skeletons, empty messages, error retries, accessible row actions, keyboard copy where appropriate, column visibility saved locally, optional sticky identifier/action columns. Don't force fixed heights if a page has very few rows; avoid nested page-level horizontal scroll. Server-side pagination to avoid downloading full history.

## Consistent layout and modes

Sidebar, sticky top header, breadcrumbs, global search only if operationally useful, light/dark colors via Nuxt UI tokens, reasonable maximum line length, responsive grid and dialog sizing. Respect Windows printing semantics and A4 CSS. No forced background boxes on labels unless appropriate. Date/time shown in local Asia/Phnom_Penh timezone; timestamps stored UTC. Khmer/English fonts chosen from appropriately licensed sources and embedded in backend PDF. Never commit private font binaries from third parties without licensing review.

## Component cleanup policy

1. Search all imports/routes/references and dynamic component usage.
2. Add replacement and migrate all call sites gradually.
3. Run tests and build, inspect UX/permissions.
4. Remove only proven-unused files and stale dependencies; never delete historical migrations or API endpoints solely because a page was merged.
5. Maintain a removal register listing each removed file, why, replacement, evidence of no references, and rollback commit.

## UI acceptance

No duplicated POS/Finance payment logic; shared UOM behavior in POS/Purchase/Return; all form fields consistently aligned; table pagination always reachable; no loading-only dead ends; dark/light contrast and Khmer wrapping verified; keyboard cashiers can complete normal sale without excessive clicks.


## Shared Sales/Purchase Report UI pattern

Sales Report and Purchase Report must compose the same `DataTable`, `ReportFilters`, `DocumentDetailDrawer`, `MoneyAmount`, `PaymentBreakdown`, `DocumentPrintActions`, `StatusBadge`, `ConfirmDialog` and `EmptyState` foundations. Pass typed configs, rather than copying tables or scattering conditionals throughout one oversized component. The Purchase Report return action invokes purchase-return business APIs, while Sales Report invokes sale-return APIs. Keep independent permissions and audit semantics.


## Reusable Finance, Master Data and Archive UX (NEW REQUIREMENTS)

Audit current components before introducing any of the following **logical** components; build them only if reuse is demonstrated:

| Pattern | Reuse target | Key behavior |
|---|---|---|
| `MoneyAmount` / `CurrencyDisplay` | All finance reports | Historical frozen rate, source currency and reporting base currency; never JS-float accounting truth |
| `FeatureSettingsPanel` | Administration Settings | Mode/feature visibility controls, prerequisites and preview; no unsafe disable switch |
| `ArchiveActionDialog` / `RestoreAction` | Master Data, users, Archive | Clear confirmation, optional reason, dependency-check error |
| `ArchiveTable` | Administration Archive | Server pagination/filter module, archived-by/date, restore and conditional purge |

- Follow existing DataTable, drawers, modal/dialog, form field, toast, permission and print-wrapper patterns. Do not create a second financial table framework.
- New Finance pages share consistent layouts, export actions, accessible keyboard navigation, empty/error/loading states, drill-down and source-document links.
- There is no accounting-mode UI (ledger subsystem removed 2026-11); the only accounting surface is Finance → Accounting Periods (read-only table with privileged close/reopen actions).
- Archive actions use the same row-action infrastructure in Master Data; users see `Archive` rather than destructive `Delete` for master records. Permanent Delete requires elevated confirmation and a fresh server eligibility check.
- All print previews (invoices, purchase documents and finance statements) reuse the existing browser HTML/A4 pipeline, not an invented backend PDF renderer. Reuse locally bundled Khmer fonts.

# MJ Printing — OpenCode Agent Instructions

> This is the root entrypoint for work on an **existing** MJ Printing system. It is not permission to rewrite the app. This pack contains **10 Markdown files** (this one plus `docs/01`–`docs/09`) and **one** read-only SQL snapshot (`docs/schema.sql`). All routes and target designs in these files are **requirements**, not evidence of implemented behavior.

## Goal and stack

Keep the existing Nuxt/Nuxt UI frontend, FastAPI modular backend, PostgreSQL and Redis. **File storage and backups are the local filesystem through Docker bind mounts — MinIO/S3 is retired.** The deployed stack is exactly four containers (PostgreSQL, Redis, FastAPI, Nuxt frontend). Deploy to one local machine/server, with optional private-LAN browser access for multiple cashiers. Do not introduce React, microservices, Kubernetes, another database, an object-storage server, or a Telegram container.

## Required reading order

1. `docs/01-product-navigation.md` — approved information architecture, route migration.
2. `docs/02-ui-design-reuse.md` — reusable Nuxt UI, tables, forms, accessibility.
3. `docs/03-pos-sales-invoices.md` — unified POS, invoice editing, returns, PDF.
4. `docs/04-inventory-purchases-uom.md` — inventory, purchasing, multi-UOM.
5. `docs/05-finance-payments-periods.md` — payments, AR, AP, finance, closing.
6. `docs/06-setup-administration.md` — master data, roles, settings, audit.
7. `docs/07-api-database-contracts.md` — API contracts, schema gaps, migrations.
8. `docs/08-local-ops-backup-security.md` — Docker, bind-mounted storage, backups, printing ops.
9. `docs/09-phases-tests-acceptance.md` — delivery and acceptance criteria.
10. `docs/schema.sql` — read-only snapshot of the REAL PostgreSQL schema (30 tables, Alembic `0047_purchase_service_lines`). Reference only; never apply it to a database. Regenerate it when models or migrations change.

## Mandatory first step: audit before edit

- Inspect actual repository, active dependency versions, Nuxt routing, FastAPI routers, SQLAlchemy models, Alembic migrations, current Docker Compose, runtime config, existing UI components, tests and existing docs.
- `docs/schema.sql` is a **read-only pg_dump snapshot of the real database** (30 tables at Alembic `0046_remove_batches_fifo_expiry`). The accounting ledger subsystem (journal entries, GL, trial balance, balance sheet, cash flow, accounting mappings, chart of accounts, opening balances and their auto-posting hooks) was **removed by business decision 2026-11** via migration `0045_remove_accounting_ledger`; `accounting_periods` (closed-period control) is kept. The inventory batch/lot + FIFO + expiration-tracking subsystem was **removed** via migration `0046_remove_batches_fifo_expiry` (stock availability/costing come from `stock_balances` only). Do not reintroduce these features without new business approval. The old ChatGPT-authored proposal files (`proposed_schema.sql`, `schema_changes.md`, `schema_documentation.md`, `database_relationships.md`) were **removed** and are not authoritative for anything. `mj-stock-expert.md` documents an existing FastAPI modular backend but must be checked against code.
- Record discrepancies in a short, source-linked audit; mark `IMPLEMENTED`, `PARTIAL`, `MISSING`, `PROPOSED`, `CONFLICT`, or `NEEDS BUSINESS APPROVAL`.
- Preserve historical invoices, stock, payments, customer/supplier relationships, document numbers, audit logs and authorization semantics.
- Never apply `docs/schema.sql` to a live DB (it is a snapshot, not a migration). Schema changes go through Alembic + SQLAlchemy models only. Never reset, drop tables, or rewrite history without explicit authorization, a tested restore and a reviewed migration.

## Development rules

1. Work **one phase at a time** per `09-phases-tests-acceptance.md`. Do not bulk-delete old routes or logic before migration.
2. Reuse existing Nuxt UI components first; then extract common components. Prefer Vue-oriented packages; `@tanstack/vue-query`, `@tanstack/vue-table`, and `@tanstack/vue-form` only if justified after current code audit. Nuxt UI's built-in forms/tables may already satisfy requirements.
3. Keep existing business service boundaries. Consolidated navigation **does not imply combining database tables or backend modules**.
4. All money uses Decimal on backend and NUMERIC in PostgreSQL; all stock quantity/conversions use Decimal. Frontend formatting never owns accounting truth.
5. Post transaction effects and payment allocations atomically, safely under concurrent users; use idempotency/locking; no double stock decrement or duplicate invoice.
6. Closed accounting periods block unauthorized posting/editing; use dated correction/reversal transactions where needed. Do not edit posted history in place.
7. Payment/return/confirm operations must be permission-controlled, server-validated, and audit-logged.
8. Disable/remove unwanted Telegram and Google Sheets backup integration **only after checking references**, including schedules, secrets, routes, settings and history. Never remove unrelated Google integration.
9. Replace removed UI routes with redirects where safe; preserve existing deep links and tests until consumers are migrated.
10. Ensure bilingual Khmer/English A4 invoice output follows the provided invoice image; eliminate `#VALUE!` and enforce accurate amounts, page breaks, font embedding.
11. Never hardcode exchange rates, company identity or print metadata; manage these through authorized settings and snapshot the transaction rate.
12. Keep documentation in sync with actual implemented behavior, including limitations and decisions.

## Agent execution loop

Read task + related docs → inspect current code → identify reuse points and risks → write small phase plan → implement → run targeted tests → exercise failure and concurrency scenarios → update relevant docs → report files changed, migrations, verification, unresolved decisions.

## Non-goals unless separately approved

No public cloud deployment, no hardcoded exchange rate, no React migration, no separate POS/sales databases, no arbitrary deletion of financial history, no automatic expiry tracking, no new GL/accounting journal, no silent/unattended printer integration in initial release, no broad codebase rewrite.


## FINAL approved navigation (do not revert to earlier drafts)

The user has approved **Dashboard, POS, Inventory, Sales Report, Purchase Report**, the **FINANCE** group with **Payments, Accounts Receivable, Accounts Payable, Expenses & Reports, Accounting Periods**, **Setup** with **Categories, Brands, Units of Measure (UOM), Customers, Suppliers**, and **Administration** with **Users, Roles & Permissions, Audit Logs, Document Sequences, Settings**. FINANCE is a group heading; do not add an extra Finance overview page by default.

**Purchase entry lives in Inventory. Purchase history, supplier purchase details, purchase returns and purchase A4 PDFs live in Purchase Report (`/reports/purchases`).** Sales returns live in Sales Report. This supersedes older docs that grouped purchase returns in Inventory or removed Purchase Report. Apply this distinction to all routes, services, UI and tests.

## Execution command for OpenCode

1. Inspect current code and compare with the ten documents; record conflicts and missing work.
2. Update an existing implementation incrementally, starting with data safety and shared components, then navigation, POS/Sales, Inventory/Purchase Report, Finance, Setup/Admin and deployment.
3. Require a verified PostgreSQL backup and isolated restore test before destructive migrations.
4. For each phase: report changed paths, reused code, migrations, endpoint contracts, automated/manual test results and remaining blockers.
5. **Do not claim completion unless corresponding tests actually run and pass.** Do not remove working features or historical rows because their menu link has been removed.

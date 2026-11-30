# 03 — Unified POS, Sales Report, Returns and A4 Invoices

> **UI visibility 2026-11-28:** fully returned sales are omitted from the main Sales Report table and its visible-row export; their returns remain in Sales Return. Partial returns keep the original invoice visible until all lines are returned. Original documents, receipt links, payments and complete system exports remain available. Reverse Back restores visibility through the existing cumulative returned quantities. Return checkout uses one page-level Return Mode banner and a return icon on Confirm return.

> **DECISION 2026-11 — POS Delivery, Split/mixed-currency payments and A5 REMOVED (business approval).**
> The POS delivery fee / delivery-info dialog is gone — a sale is subtotal only
> (legacy invoices with a stored `delivery_price` still print that row).
> Split/multi-tender and mixed-currency checkout are gone — one payment in the
> document currency (a USD or KHR sale keeps its own currency and saved rate).
> Invoices print on **A4 only** (A5 removed; the shared renderer is unchanged).

## Single sales engine

The uploaded proposed database uses one `sales` header and `sale_items` for both POS/walk-in and normal sales. Maintain a **single POS workflow** supporting STOCK and SERVICE lines, rather than separate independent checkouts.

## POS functional requirements

- **Dimensional billing (2026-11-28):** POS and Purchase both use per-piece m² = Height × Width, then billed stock quantity = m² × manually entered Qty, then amount = billed quantity × unit price per m². Dimensions and billed quantities retain four decimals with matching decimal half-up calculations. Changing or clearing dimensions never replaces the entered POS Qty. Plain count lines continue Qty × price. Backend totals remain authoritative. **Printed/display columns (2026-11-30):** the A4 invoice and POS (cart + checkout, display only) show the **m² column as the total billed area = Height × Width × Qty** (bilingual header ម៉ែត្រ / m² — Khmer reads ម៉ែត្រ per the reference form) and the **Qty column as the piece count** (stored billed m² ÷ per-piece area on return/edit/reprint lines). Stored quantities, stock and amounts are unchanged — this is a display projection only.

- **Checkout customer / optional charge (2026-11-28):** Customer Name searches the active Customers list by name, phone or address; quick-created customers become selectable. Additional Charge (optional) increases the invoice total as one normal manual service line named Additional charge. Changing/clearing the field replaces/removes that one local row; it never allocates old-debt payments or moves stock. Currency switching converts it with the other cart prices. Saved invoices show the charge as a service line for printing, history, eligible editing and returns; their separate charge-entry field is hidden to avoid duplicating an existing saved charge. The backend remains authoritative for totals/payment/debt; no schema migration.

- **POS layout (updated 2026-11-28):** desktop product browser/cart use 35%/65% of the space remaining after the panel gap. Product cards stay in three columns, with names/prices above their add button. Manual service descriptions expand through unused dimension/area columns; screens below the desktop breakpoint retain stacked panels.

- Product/service search, customer selector with seeded walk-in record, cart lines, prices, discount, notes and printing specifications, multiple UOMs per product (dynamic per-line UOM select).
- Pricing models: `COUNT` for pieces/pages/packs/jobs; `AREA` for dimension-based services using documented area units and a clear definition of copies. Do not double-count number of copies when `quantity` is already total area.
- Product-specific UOM conversion and pricing; snapshot `uom_id`, `conversion_factor`, `quantity`, `quantity_in_base`, `product_name`, `unit_price`, discount, dimensions and cost where applicable.
- Services do not alter stock by default. Stock products cannot oversell unless a specific authorized negative-stock policy exists (none assumed).
- One invoice may contain products and services, including optional materials and job notes. Optional future work-order workflow is **out of scope** unless approved.
- **Manual SERVICE line (implemented 2026-11):** the cart header has an **Add Service** button; the new row is typed directly in the cart — a free-text **Description** and an **Amount** (quantity fixed at 1). No product, no UOM, no stock movement, no cost snapshot; the amount joins the subtotal and the description prints on the invoice (`sale_items.product_id` is NULL, description stored in `product_name`, migration `0048_sale_service_lines`). Service lines cannot be edited into a lower total than the recorded paid amount and never restock on return.
- **Sale UOM follows the product's Base UOM (implemented 2026-11):** cost/sale prices on the product master are prices for ONE **Base UOM** unit — never a hardcoded m². POS product cards show `price / <base UOM>`, every new cart line starts at that base price (editable per line), and the line UOM can be switched to any of the product's conversions; switching converts to/from the product's existing base UOM (base qty = entered × factor). The stored line keeps quantities in the base unit plus a **UOM snapshot** (`uom_code` + `uom_factor`, migration `0049_sale_item_uom`) so the printed invoice shows the selected unit: entered quantity = base ÷ factor and unit price = per-base × factor (line total unchanged). Sold-by-area lines still bill in m² and carry no UOM snapshot.
- **Cart qty input + TEMPORARY invoice extra text (implemented 2026-11-28):** the cart Qty column is a single typeable number field (no stepper, no native spinner arrows) clamped to `[1, stock]` — the clamp counts sibling lines of the same product. Every product line also has an optional **Extra text (this invoice only)** input; the text is sent as the line `description` and the backend appends it to the sale item's `product_name` snapshot (max 200 chars, product name kept whole). The real product name is never updated; edit mode recovers the extra text from the snapshot so re-saving appends it exactly once.
- **Duplicate product lines (implemented 2026-11-28):** clicking the same product again adds ANOTHER cart line (each click = one new line, no merge/bump), so the same product can be sold twice with different extra text. Cart lines are identified by a unique `key` (not the product id); the backend's POS checkout/invoice-edit no longer rejects duplicate product ids — stock decrements once per line quantity.
- Money: backend recalculates totals with `Decimal`, KHR per USD exchange-rate convention; never take client totals as truth.
- **One payment** in the document currency (single tender; no split rows, no paying in the other currency — removed 2026-11).
- **Zero-paid checkout (fixed 2026-11-28):** Cash/Bank are tender choices and accept Paid = 0. `SaleCreateRequest` previously rejected this before service validation, causing the generic 422 toast. The existing service creates the registered customer's full unpaid receivable, records no zero-value payment and blocks walk-in debt; negative payments remain rejected. Regression tests use the reported 3.43 × 7.3 × 10 × $100 + $12 service = $25,051, including retry safety and later debt collection (`backend/tests/modules/pos/test_zero_paid_checkout.py`).
- Single submit prevents duplicate clicks; backend idempotency key + transaction lock protects retry/concurrent checkouts. Show explicit success/failure and invoice ID.

## Sales Report is invoice manager

Canonical existing route `/reports/sales`. It owns searchable history and **actions**: View, Print A4, PDF, Edit (if allowed), Return, Collect/View Payments, Customer link, Activity. Full/partial returns launch within report; no separate sidebar Sales Return. Use server-side pagination and filters (date, cashier, customer, invoice, payment/sale status, currency).

### Editing invoices

- `GET` existing invoice including lines/payment/return flags; call `/pos?invoice=<id>&mode=edit` or equivalent existing router to prefill the **same invoice**, not create a new one.
- **Draft/unposted** invoices: editable within permissions and open period. Existing proposed `sales` statuses do not include Draft; audit and explicitly design a draft lifecycle before promising this.
- **Posted/completed** invoices: do not rewrite historical lines directly after inventory/payments/returns; use controlled correction (reversal plus replacement or documented adjustment) with relationship to original, audit reason, numbering and permission. Paid or returned documents require additional guards; closed-period invoices read-only.
- Concurrency: optimistic version check or row lock; show 'invoice changed by another user' instead of overwriting.
- Preserve original invoice number and PDFs/history according to approved policy; don't recycle identifiers after cancellation.

### Sales returns

Return from original `sale_id`, eligible item line, and remaining quantity; partial/full return and restock decision. Atomically update returned quantities, return records, `sales.total_returned`, AR reduction and/or cash refund, and stock only when returnable stock is restocked. Never allow double return or return beyond original amount. Service refund may not add stock. Consider UOM conversion of returned quantity in same product base unit.

**Reverse Back (implemented 2026-11, migration `0050_return_reversal`):** the Sales Report returns table and the Purchase Report returns table have a **Reverse Back** row action (permissions `pos.return_reverse` / `stock.return_reverse`, mandatory reason). The reversal preserves the return document (marked with who/when/why), restores the returned quantities and the document status, undoes the stock effects with compensating movements, posts ONE compensating negative payment for the refund/supplier credit and restores the customer/supplier debt balance. Reversed returns are excluded from the finance aggregates; the same return cannot be reversed twice.

## A4 Khmer/English invoice specification

The user-provided invoice screenshot is the visual reference (not a definitive data model). The printed A4 invoice includes company logo and bilingual name, address/phones, customer, invoice no/date, operator, item rows (description, height, width, unit, qty, unit price, amount), subtotal/discount/delivery (as applicable), total, deposit/paid, outstanding balance, KHR equivalent at frozen rate, notes and customer/seller signatures.

- Use **one** shared backend PDF renderer with fixed A4 page dimensions, exact number formatting, Khmer font embedding, long-description wrapping, page headers repeated on multi-page invoices, and page break safety. Print preview/download are frontend concerns. Browser invoice pagination (2026-11-28): pages are **filled sequentially to the paper** — page 1 is packed to its full row budget before anything moves to page 2 — and the invoice header (letterhead + customer/seller info) prints **only on page 1**; continuation pages hold more rows (table column header still repeats, totals/signatures only on the last page).
- Do not hardcode business header or logo; retrieve settings and snapshot any legally/business-critical invoice details as required.
- Fix the observed `#VALUE!` balance symptom by computing monetary fields from numeric/Decimal values server-side.
- For each saved invoice print: never recompute original sale totals from current product price or current FX rate; avoid mutating historical prices.
- Standard paper browser print can show print dialog; silent thermal printing requires separate approved integration and is out of initial scope.

### Implemented invoice pipeline (current state)

**All PDF paths use portrait A4 (2026-11-28):** browser invoice/purchase print CSS explicitly declares `A4 portrait`. Generic table exports and every PDF in the system-export ZIP also use portrait A4; their Settings-driven logo/name/description/address/phone letterhead, report title and period repeat on every report page. Report tables keep all columns together across the printable width; shaped text measurements allocate column widths and fit each full cell on one line at a smaller font where needed. Column groups are no longer used (user follow-up). Very wide datasets necessarily use smaller text. Compact letterheads place the logo beside the name/details without empty-field rows or excess vertical padding; browser invoice/purchase headers use the same tighter spacing. Purchase documents flow across pages rather than clipping at a fixed section height; bilingual headings stack and numeric cells wrap within their columns. Browser Save-as-PDF still uses the same shared invoice/purchase HTML.

**Follow-up layout audit (2026-11-28): PARTIAL → refine shared print CSS.** The totals amount cells currently occupy about 13.4% of the paper while Unit Price + Amount occupy 23%; align the value boxes to that combined width. The 22%/78% letterhead grid shifts its title right of page center. App Info already offers Description, but the backend returns an empty description and ignores writes. Center the title/details with balanced logo space and connect that existing settings field for invoice, purchase and report letterheads. No migration or financial calculation changes.

**IMPLEMENTED (2026-11-28):** totals value cells now span the combined **Unit Price + Amount** width (23% of the item grid), including the KHR equivalent row. The shared letterhead centers the title/details on the page with equal side spaces; logo and title share their first-row vertical center. App Info **Description** persists through `shop.description`, supports multiple lines, and appears above the multiline address/phone on POS, Sales/AR reprints, purchase documents and report exports. Settings → App Info is the authorized source; sample text in visual fixtures is not production company metadata. Extra header space is reserved in invoice pagination.

- **One renderer, one paper size:** `frontend/app/utils/print/invoice.ts` builds the bilingual **A4** document for POS checkout, Sales Report reprints, customer-history reprints and Save-as-PDF. Printing uses the browser print dialog. Legacy USD invoices with rate=1/missing ask for a print-only USD→KHR rate first; this never changes their saved history.
- **Shared reference form (updated 2026-11-28):** stacked Khmer/English metadata, red invoice number, gray bilingual item headings, continuous blank grid, total/deposit/balance, fixed approved notes and two signatures follow root `invoice.png`. `utils/print/letterhead.ts` shares the Settings-driven centered logo/name/description/address/phone with purchase documents. POS prefers the saved receipt's line totals/subtotal/grand total, as do Sales/AR reprints. Wrapped item descriptions reserve extra page space.
- **Logo follow-up (2026-11-28):** after the initial 20% increase, the user requested another 50% increase over that current size. Shared invoice/purchase logo width is now 180% with a 136.8px height cap, centered in the left zone. Browser measurement confirms width ×1.5 and height approximately ×1.5 relative to the previous version; visual review confirms the short invoice remains one portrait A4 page with full contacts, notes, totals and signatures. Fourteen focused branding/print/artifact tests passed.
- **Compact invoice follow-up (2026-11-28):** print margins are 5mm (287mm printable height); product rows use 12px regular text and bilingual table headers use a blue-gray highlight with exact print color adjustment. The larger logo is positioned independently of the two letterhead text rows so it cannot create a gap between company title and address. Letterhead is compact at 100px minimum height, with reduced spacing before customer details and table. Pagination budgets match the new page geometry. Full frontend suite: 333 tests passed; scoped ESLint and five browser-generated short/long A4 sale/purchase samples passed, with visual confirmation of intact notes, totals and signatures.
- **Invoice subtitle removal (2026-11-28):** sale invoices omit the configured service-description subtitle (Khmer service line / Printing & Design Services), per user request. Company title, logo and fixed contact lines remain. The shared sale renderer applies this to POS print and historical invoice reprints; Settings and other document types are unchanged.
- **Latest export branding rule (2026-11-28):** the five fixed Khmer terms and `ចំណាំ / Note` appear only on sales invoices, overriding the earlier all-document policy. Report PDFs (including customer/supplier statements and ZIP reports), Excel sheets and purchase documents omit those fixed terms. Purchase transaction-specific comments remain separate. PDF company name/details use equal left/right logo reserves to center them on the physical portrait A4 page; the logo stays left. Address/phones remain static.

- **After checkout:** POS prints the invoice immediately through the browser print dialog; Sales Report / customer history print on click. "Save as PDF" in the browser dialog downloads the file.
- **Bundled fonts:** the print document embeds the vendored Hanuman (SIL OFL) Regular/Bold files from `public/fonts` via local `@font-face`; no Google Fonts request is needed for printing on an offline LAN.
- **Money safety:** every printed amount is finite-checked; missing/NaN/Infinite inputs become 0 and a missing balance derives from `total + prior debt − deposit`. The paper can never show `#VALUE!`, `NaN` or `Infinity`.
- **Static branding override (2026-11-28, user-approved):** invoice/purchase letterheads and PDF/Excel reports use the exact bilingual #168 address and four telephone numbers requested by the user. The five approved Khmer terms appear under `ចំណាំ / Note` as red bullet notes. Frontend constants live in `frontend/app/utils/print/brand.ts`; backend constants in `backend/app/shared/export/letterhead.py`. These replace the earlier two-note policy and Settings-driven printed contacts. Company name, logo and optional service description remain configurable. Purchase document-specific notes remain separately labelled. No stored invoice amounts or Settings are rewritten.
- **KHR equivalent (2026-11-28):** USD total × saved KHR-per-USD quote, rounded to whole riel. The quote appears in invoice metadata. A KHR source invoice printed as USD retains its original KHR total rather than multiplying it again. Rate=1 on historical USD documents is an identity placeholder, not a usable quote; the renderer never prints a false 1:1 riel total. New USD checkout requests a real rate before posting and saves it through the existing `exchange_rate` field. Cancellation does not post the sale. There is no hardcoded FX quote or migration.
- **Save-as-PDF limitation:** the downloaded PDF is produced by the browser print engine from the same HTML (identical shaping/layout); no separate server-side PDF endpoint exists, so the backend-renderer requirement above remains **PARTIAL**.
- **Eligible edit:** `PATCH /pos/sales/{id}` refuses invoices dated inside a closed period (checked on the invoice's own date), refuses returned invoices, and refuses an edit that would drop the total below the recorded paid amount — an invoice correction is **not** a money-out event; real refunds go through the explicit sales-return/refund workflow.
- **Erroneous payments** are reversed via `POST /pos/payments/{id}/reverse` (permission `payment.reverse`, mandatory reason, one compensating negative entry — see docs/05).

## Customer history and statements

Within Master Data → Customers details show sales, returns, payments, AR, invoice print/reprint, date and status filters, PDF customer statement. Document currency totals shown separately; report USD equivalent using each historical snapshot. Never expose other customers' data to users without permission.

## Failure & edge cases

Multiple cashiers buy last stock simultaneously; network retry after committed transaction; customer deleted/renamed after sale; stale UOM price; service line refund; return after partial payment; full return and residual balance; over/underpayment of the single tender; print failure after successful sale (sale remains saved and reprint available); invoice edited in another session; closed-period edit; zero-amount sale policy needs business approval.

## Acceptance tests

- Mixed STOCK+SERVICE sale updates stock only for STOCK; correct USD/KHR totals; one invoice.
- UOM conversion and selected unit appear on invoice, persist unchanged after master-data edits.
- Single-tender payment posts once, appears in Finance and reduces AR correctly.
- A4 print uses Khmer correctly, amount/balance match backend and shows no `#VALUE!`.
- Sales Return is accessible from Sales Report and posts correct return/refund/stock changes without duplicates.
- POS edit of eligible same-ID invoice works; protected invoices cannot be silently overwritten.


## Sales Report vs Purchase Report boundary

Sales Report is the **only sales-invoice history and sales-return manager**; Purchase Report is the **only supplier purchase-history and purchase-return manager**. Both reuse list tables, document actions, preview/PDF components, status filters and payment summaries, but use separate backend business services and authorization scopes. A purchase return must not appear as a sales return, and a supplier payment must not be recorded as a sale payment.


## Delivery (REMOVED 2026-11)

The Delivery module was withdrawn by business decision — the backend tables had
already been dropped (migration `0038_remove_delivery_notes`); the POS delivery
fee / delivery-info dialog and the remaining UI traces were removed 2026-11.
`sales.delivery_price` stays on the schema only as historical data: legacy
invoices with a stored delivery fee still print their Delivery row, and new
sales never carry one. There is no delivery navigation, no `DEL-*` sequence and
no delivery workflows anywhere in the product.

**No automatic journal posting (business decision 2026-11):** the accounting ledger subsystem was removed; POS writes only its own operational records (sales, payments, returns, debts). The only accounting integration left is the **closed-period guard** — a confirmed sale whose date falls inside a CLOSED accounting period is refused (`assert_period_open`). Financial reporting truth lives in the Finance Report/Payments ledgers, not a GL. See docs/05 for period policy.

**Archive safety:** posted invoices, payments and sales returns are never subject to a generic delete/archive restore workflow. Use existing cancellation/return/reversal states; historical records remain visible even if products/customers later become archived.

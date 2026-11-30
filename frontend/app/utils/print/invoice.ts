import { formatMoney, formatNumber, formatDate, formatDateTime } from '~/utils/format/format-service'
import { cartTotal, lineNet, linePieceCount, lineTotalAreaM2, roundMoney, uomDisplayQuantity, uomDisplayUnitPrice, type PosCartLine } from '~/utils/pos/cart'
import { effectivePaperStyle, escapeHtml, printHtmlDocument, printPageCss, type PrintPaperSize, type PrintStyleOverride } from '~/utils/print/html'
import { buildLetterheadHtml } from '~/utils/print/letterhead'
import { buildDocumentNotesHtml, DOCUMENT_NOTES } from '~/utils/print/brand'
import type { SaleReceipt } from '~/repositories/contracts/entities'

/** Approved fixed invoice terms, matching the supplied reference form. */
export const INVOICE_NOTES = DOCUMENT_NOTES

export type SaleInvoicePrintLine = Pick<
  PosCartLine,
  'name' | 'quantity' | 'unitPrice' | 'height' | 'width' | 'areaM2' | 'pieces' | 'uomCode'
> & { lineTotal?: number }

export type SaleInvoicePrintInput = {
  shopName: string
  invoiceNo: string
  dateLabel: string
  customerName: string
  cashier: string
  currency: string
  lines: SaleInvoicePrintLine[]
  /** Authoritative saved amounts; cart-derived fallback is for unsaved previews. */
  subtotalAmount?: number
  totalAmount?: number
  deliveryPrice?: number
  /** Customer's open (unpaid) debt before this sale — printed as ខ្វះមុន. */
  previousDebtAmount: number
  /** Cash received at checkout (covers this sale + any settled previous debt). */
  depositAmount: number
  /** Amount still owed after this sale, including previous debt not settled now. */
  outstandingAmount: number
  /** Currency to render the printed document in (defaults to `currency`). */
  displayCurrency?: string
  /** KHR per USD snapshot, also used for the equivalent Total in KHR row. */
  exchangeRate?: number
  /** Letterhead (App Info branding): logo, business name, address, phone. */
  logoUrl?: string
  businessName?: string
  businessDescription?: string
  businessAddress?: string
  businessPhone?: string
  /** Customer contact shown in the info block. */
  customerAddress?: string
  customerPhone?: string
  /** Free-text amount in words (printed as an empty line when omitted). */
  amountInWords?: string
  /** Legacy payload retained for compatibility; approved fixed terms take precedence. */
  notes?: string[]
  /** Flexible print style from Administration → invoice settings. */
  style?: PrintStyleOverride
}

/**
 * Resolve a printable amount. Missing, NaN and infinite values become 0 so the
 * paper can never show `#VALUE!`, `NaN` or `Infinity` (docs/03 §A4 invoice).
 */
function printableAmount(value: unknown): number {
  const amount = Number(value)
  return Number.isFinite(amount) ? amount : 0
}

/** Number-ish → number, else undefined (for optional UOM factors on records). */
function toNumber(value: unknown): number | undefined {
  const parsed = Number(value)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : undefined
}

/**
 * Print-currency choice made in the document print chooser: the paper
 * currency (USD/KHR, defaulting to the record currency) plus the exchange
 * rate applied when the print currency differs from the record currency.
 */
export type PrintCurrencyChoice = {
  currency: string
  exchangeRate?: number
}

/**
 * Format an amount for the printed document, converting between the record
 * currency and the print currency when they differ. Rate is always stated as
 * **1 USD = X KHR**; KHR amounts are rounded to whole riel (no decimals).
 */
function formatPrintMoney(
  value: unknown,
  recordCurrency: string,
  displayCurrency: string,
  exchangeRate: number,
): string {
  const amount = printableAmount(value)
  const converting = displayCurrency !== recordCurrency && exchangeRate > 0
  const converted = converting
    ? (displayCurrency === 'KHR' ? amount * exchangeRate : amount / exchangeRate)
    : amount
  const code = converting ? displayCurrency : recordCurrency
  if (code === 'KHR') {
    // Whole riel, symbol after the amount (1,019,000៛).
    return `${formatNumber(Math.round(converted), { maximumFractionDigits: 0 })}៛`
  }
  return formatMoney(converted, code)
}

function asCartLine(line: SaleInvoicePrintLine): PosCartLine {
  return {
    key: `print-${line.name}`,
    productId: '',
    imageUrl: null,
    availableStock: 0,
    ...line,
  }
}

/** Physical-sheet layout decision for an invoice, derived from the paper budget. */
export type InvoiceLayout = {
  paperSize: PrintPaperSize
  /** Actual product rows in the invoice. */
  productRows: number
  /** Rows (products + blank grid) that fit on the final page above the footer. */
  firstPageCapacity: number
  /** Blank grid-row budget on a one-page invoice (0 for multi-page invoices). */
  fillerRows: number
  /** Product-row capacity on pages that do not carry totals/signatures. */
  continuationPageCapacity: number
  /** Actual product rows assigned to each physical sheet. */
  pageRows: number[]
  /** Blank grid-row budget on each sheet. */
  pageFillerRows: number[]
  /** Estimated printed pages (>= 1). */
  pages: number
  /** True when product rows overflow past page 1. */
  multipage: boolean
}

/**
 * Decide the invoice layout for a paper size.
 *
 * `productWeights` is one grid-row weight per product line (wrapped names
 * count extra rows). Pages are FILLED SEQUENTIALLY to the paper: page 1 is
 * packed to its full capacity before anything moves to page 2, and so on —
 * no balancing across sheets.
 *
 * Page roles on a multi-page invoice:
 * - page 1: letterhead + customer/seller info + table header, NO totals
 *   (its capacity is the printable height minus those blocks);
 * - middle pages: table header only — the letterhead/info header is NOT
 *   repeated, so the sheet holds more rows;
 * - last page: table header + totals/signatures.
 *
 * When the products fit the single-page budget, the leftover space is filled
 * with blank grid rows so the table reaches the totals block.
 */
export function planInvoiceLayout(
  productWeights: number[],
  paperSize: PrintPaperSize = 'A4',
  styleOverride?: PrintStyleOverride,
): InvoiceLayout {
  const style = effectivePaperStyle(paperSize, styleOverride)
  const weights = productWeights.map(weight => Math.max(1, Math.ceil(Number(weight) || 1)))
  const rows = weights.length
  const weightSum = weights.reduce((sum, weight) => sum + weight, 0)
  // Single page: letterhead + table header + totals/footer all present.
  const firstPageCapacity = Math.max(
    1,
    Math.floor(
      (style.printableMm - style.headerMm - style.tableHeadMm - style.footerMm - style.safetyMm)
      / style.rowMm,
    ),
  )
  // Overflow page 1: letterhead + table header, no totals block yet.
  const overflowFirstPageCapacity = Math.max(
    1,
    Math.floor((style.printableMm - style.headerMm - style.tableHeadMm - style.safetyMm) / style.rowMm),
  )
  // Middle pages: table header only — no letterhead, no totals.
  const continuationPageCapacity = Math.max(
    1,
    Math.floor((style.printableMm - style.tableHeadMm - style.safetyMm) / style.rowMm),
  )
  // Last page: table header + totals/signatures, no letterhead.
  const lastPageCapacity = Math.max(
    1,
    Math.floor(
      (style.printableMm - style.tableHeadMm - style.footerMm - style.safetyMm)
      / style.rowMm,
    ),
  )

  if (rows <= firstPageCapacity) {
    return {
      paperSize,
      productRows: rows,
      firstPageCapacity,
      fillerRows: firstPageCapacity - weightSum,
      continuationPageCapacity,
      pageRows: [rows],
      pageFillerRows: [firstPageCapacity - weightSum],
      pages: 1,
      multipage: false,
    }
  }

  // Multi-page: fill each sheet to the paper before starting the next one,
  // and do NOT pad with blank/free-space rows — the table simply ends after
  // the last product line on each sheet.
  const pageRows: number[] = []
  const pageFillerRows: number[] = []
  let cursor = 0
  // Page 1 (letterhead, no totals). When page 1 alone holds every product,
  // a final sheet still follows for totals/notes/signatures — the products
  // already filled the paper, so the signature block gets its own page.
  const first = takeWeightedPage(weights, 0, overflowFirstPageCapacity)
  pageRows.push(first.count)
  pageFillerRows.push(0)
  cursor += first.count
  while (cursor < weights.length || pageRows.length === 1) {
    const remainingWeight = weights.slice(cursor).reduce((sum, weight) => sum + weight, 0)
    const page = remainingWeight <= lastPageCapacity
      ? takeWeightedPage(weights, cursor, lastPageCapacity)
      : takeWeightedPage(weights, cursor, continuationPageCapacity)
    pageRows.push(page.count)
    pageFillerRows.push(page.count === 0 ? page.capacity : 0)
    cursor += page.count
  }
  return {
    paperSize,
    productRows: rows,
    firstPageCapacity,
    fillerRows: 0,
    continuationPageCapacity,
    pageRows,
    pageFillerRows,
    pages: pageRows.length,
    multipage: true,
  }
}

/** Greedy fill: pack whole lines into one sheet until the row budget is used
 *  (a line that alone exceeds the budget is still placed, never dropped). */
function takeWeightedPage(weights: number[], cursor: number, capacity: number): { count: number, used: number, capacity: number } {
  let used = 0
  let count = 0
  while (cursor + count < weights.length) {
    const weight = weights[cursor + count]!
    if (used > 0 && used + weight > capacity) break
    used += weight
    count += 1
  }
  return { count, used, capacity }
}

/**
 * One continuous blank grid row so unused paper keeps the photographed form
 * appearance without adding many horizontal lines. Its height represents the
 * unused row budget calculated by `planInvoiceLayout`.
 */
function emptyInvoiceRows(fillerRows: number, rowMm: number): string {
  if (fillerRows <= 0) return ''
  return `
    <tr class="empty stretch" data-filler-rows="${fillerRows}" style="height:${fillerRows * rowMm}mm">
      <td class="num">&nbsp;</td>
      <td></td>
      <td></td>
      <td></td>
      <td></td>
      <td></td>
      <td></td>
      <td></td>
    </tr>`
}

/** Positive dimension/area value for the invoice grid, else blank. */
function dimensionCell(value: unknown): string {
  const amount = Number(value)
  if (!Number.isFinite(amount) || amount <= 0) return ''
  return escapeHtml(formatNumber(amount, { maximumFractionDigits: 4 }))
}

/** KHR amount (whole riel, symbol after) for the grand-total row. */
function khrMoney(value: unknown): string {
  return escapeHtml(formatPrintMoney(value, 'KHR', 'KHR', 0))
}

/**
 * Build invoice HTML. Product rows are assigned to explicit physical sheets;
 * every sheet repeats the letterhead, the customer/invoice info block and the
 * table header, while only the last carries totals and signatures. This
 * prevents a short invoice from creating a blank page 2 and makes two/three
 * page invoices deterministic.
 */
export function buildSaleInvoiceHtml(
  input: SaleInvoicePrintInput,
  paperSize: PrintPaperSize = 'A4',
): string {
  const displayCurrency = input.displayCurrency || input.currency
  const exchangeRate = Number(input.exchangeRate || 0)
  const converting = displayCurrency !== input.currency && exchangeRate > 0
  const money = (value: unknown) => escapeHtml(formatPrintMoney(value, input.currency, displayCurrency, exchangeRate))
  const lines = input.lines.map(asCartLine)
  const subtotal = input.subtotalAmount == null ? cartTotal(lines) : printableAmount(input.subtotalAmount)
  // The checkout grand total includes delivery. Keep the printed invoice in
  // lockstep with the amount saved by POS instead of showing item lines only.
  const deliveryPrice = Math.max(0, Number(input.deliveryPrice || 0))
  const total = input.totalAmount == null ? roundMoney(subtotal + deliveryPrice) : printableAmount(input.totalAmount)
  // The paper must always print a real balance. Use the caller's outstanding
  // amount when it is a finite number; otherwise derive it from the invoice
  // total + prior debt - deposit. Never emit NaN/Infinity/#VALUE!.
  const depositAmount = printableAmount(input.depositAmount)
  const previousDebtAmount = printableAmount(input.previousDebtAmount)
  const balance = Number.isFinite(Number(input.outstandingAmount))
    ? printableAmount(input.outstandingAmount)
    : roundMoney(total + previousDebtAmount - depositAmount)
  // Wrapped descriptions consume more physical space than a short item row.
  // Names are limited to 200 characters by the API; reserve one grid unit for
  // each wrapped line so totals/signatures cannot be clipped by long names.
  // Pages are filled sequentially: page 1 is packed to the paper first.
  const weights = lines.map(line => Math.max(1, Math.ceil(String(line.name).length / 38)))
  const layout = planInvoiceLayout(weights, paperSize, input.style)

  const businessName = String(input.businessName || input.shopName || '').trim()
  // MJ Printing's supplied logo is the invoice default. App Info can still
  // override it, but an empty setting must never produce a blank letterhead
  // (especially on historical reprints that only carry the shop name).
  const businessAddress = String(input.businessAddress || '').trim()
  const businessPhone = String(input.businessPhone || '').trim()
  const customerAddress = String(input.customerAddress || '').trim()
  const customerPhone = String(input.customerPhone || '').trim()
  // The reference form shows a USD total plus the equivalent grand total in
  // riel; that second line only exists when we know the USD→KHR rate.
  const showKhr = displayCurrency !== 'KHR' && Number.isFinite(exchangeRate) && exchangeRate > 1
  const totalInKhr = input.currency === 'KHR' ? total : total * exchangeRate

  const letterhead = buildLetterheadHtml({ businessName, logoUrl: input.logoUrl, businessAddress, businessPhone })

  const field = (km: string, en: string, value: string, className = '') => `<div class="inv-field"><span>${km}<small>${en}</small></span><strong class="${className}">${escapeHtml(value)}</strong></div>`

  const infoBlock = `
  <div class="inv-info">
    <div class="inv-info-left">
      ${field('ឈ្មោះសហគ្រាស ឬអតិថិជន:', 'Enterprise name/Customer:', input.customerName || '—')}
      ${field('អាសយដ្ឋាន:', 'Address:', customerAddress || '—')}
      ${field('ទូរស័ព្ទលេខ:', 'Telephone No:', customerPhone || '—')}
    </div>
    <div class="inv-info-right">
      <p class="inv-title"><span>វិក្កយបត្រ</span><span>INVOICE</span></p>
      <div class="inv-document-meta">
      ${field('លេខវិក្កយបត្រ:', 'Invoice No:', input.invoiceNo, 'inv-no')}
      ${field('កាលបរិច្ឆេទ:', 'Date:', input.dateLabel)}
      ${field('អ្នកលក់:', 'Seller:', input.cashier || '—')}
      ${input.amountInWords ? field('លុយជាអក្សរ:', 'Amount in words:', input.amountInWords) : ''}
      </div>
    </div>
  </div>`

  const lineRows = (pageLines: PosCartLine[], offset: number) => pageLines.map((line, index) => {
    // m² column = height × width × Qty (total billed area); Qty shows the
    // piece count. Plain count lines leave m² blank and print the quantity.
    const totalArea = lineTotalAreaM2(line)
    const pieces = linePieceCount(line)
    return `
    <tr>
      <td class="num center">${offset + index + 1}</td>
      <td class="product">${escapeHtml(line.name)}</td>
      <td class="num center">${dimensionCell(line.height)}</td>
      <td class="num center">${dimensionCell(line.width)}</td>
      <td class="num center">${totalArea == null ? '' : dimensionCell(totalArea)}</td>
      <td class="num center">${escapeHtml(formatNumber(pieces, { maximumFractionDigits: 4 }))}${line.uomCode ? ` ${escapeHtml(line.uomCode)}` : ''}</td>
      <td class="num center">${money(line.unitPrice)}</td>
      <td class="num center">${money(input.lines[offset + index]?.lineTotal ?? lineNet(line))}</td>
    </tr>`
  }).join('')

  const colgroup = `
    <colgroup>
      <col class="col-no">
      <col class="col-product">
      <col class="col-height">
      <col class="col-width">
      <col class="col-area">
      <col class="col-qty">
      <col class="col-price">
      <col class="col-amount">
    </colgroup>`

  let offset = 0
  const pages = layout.pageRows.map((rowCount, pageIndex) => {
    const pageLines = lines.slice(offset, offset + rowCount)
    const pageOffset = offset
    offset += rowCount
    const isLast = pageIndex === layout.pages - 1
    const noteHtml = buildDocumentNotesHtml()
    const footer = !isLast ? '' : `
  <div class="doc-footer">
    <div class="inv-footer-row">
      <div class="inv-thanks">${noteHtml}</div>
      <table class="inv-summary">
        ${deliveryPrice > 0 ? `<tr><td class="label">សរុបរង / Subtotal</td><td class="num">${money(subtotal)}</td></tr>\n        <tr><td class="label">ថ្លៃដឹកជញ្ជូន / Delivery</td><td class="num">${money(deliveryPrice)}</td></tr>` : ''}
        <tr><td class="label">សរុបបូកបញ្ចូល<small>Total (${escapeHtml(displayCurrency)})</small></td><td class="num">${money(total)}</td></tr>
        ${previousDebtAmount > 0 ? `<tr><td class="label">ខ្វះមុន / Previous debt</td><td class="num">${money(previousDebtAmount)}</td></tr>` : ''}
        <tr><td class="label">ប្រាក់កក់<small>Deposit</small></td><td class="num">${money(depositAmount)}</td></tr>
        <tr><td class="label">នៅខ្វះ<small>Balance</small></td><td class="num">${money(balance)}</td></tr>
        ${converting || showKhr ? `<tr class="rate"><td class="label">អត្រាប្តូរប្រាក់<small>Exchange rate</small></td><td class="num">1 USD = ${escapeHtml(formatNumber(exchangeRate, { maximumFractionDigits: 6 }))} KHR</td></tr>` : ''}
        ${showKhr ? `<tr class="grand"><td class="label">សរុបជារៀល<small>Total in KHR</small></td><td class="num">${khrMoney(totalInKhr)}</td></tr>` : ''}
      </table>
    </div>
    <div class="signs">
      <div class="sign">
        <div class="line"></div>
        <p>ហត្ថលេខា និងឈ្មោះ:អតិថិជន<small>Customer&#39;s Signature &amp; Name</small></p>
      </div>
      <div class="sign">
        <div class="line"></div>
        <p>ហត្ថលេខា និងឈ្មោះ:អ្នកលក់<small>Seller&#39;s Signature &amp; Name</small></p>
      </div>
    </div>
  </div>`
    return `
<section class="invoice-page${isLast ? ' last' : ''}">
  ${pageIndex === 0 ? letterhead : ''}
  ${pageIndex === 0 ? infoBlock : ''}
  <table class="lines">
    ${colgroup}
    <thead>
      <tr class="head-km">
        <th class="center">ល.រ</th>
        <th>បរិយាយមុខទំនិញ ឬសេវាកម្ម</th>
        <th class="num center">កម្ពស់</th>
        <th class="num center">បណ្តាយ</th>
        <th class="num center">ម៉ែត្រ</th>
        <th class="num center">ចំនួន</th>
        <th class="num center">តម្លៃ</th>
        <th class="num">ទឹកប្រាក់</th>
      </tr>
      <tr class="head-en">
        <th class="center">No</th>
        <th>Description of Goods or Services</th>
        <th class="num center">Height</th>
        <th class="num center">Width</th>
        <th class="num center">m²</th>
        <th class="num center">Qty</th>
        <th class="num center">U.Price</th>
        <th class="num">Amount</th>
      </tr>
    </thead>
    <tbody>${lineRows(pageLines, pageOffset)}${emptyInvoiceRows(layout.pageFillerRows[pageIndex] || 0, effectivePaperStyle(paperSize, input.style).rowMm)}</tbody>
  </table>
  ${footer}
</section>`
  }).join('')

  return `<article class="doc">${pages}</article>`
}

/** Print the invoice in the chosen paper size and print currency (POS chooser). */
export function printSaleInvoice(
  input: SaleInvoicePrintInput,
  paperSize: PrintPaperSize = 'A4',
  currencyChoice?: PrintCurrencyChoice,
): Promise<void> {
  const printInput: SaleInvoicePrintInput = currencyChoice
    ? { ...input, displayCurrency: currencyChoice.currency, exchangeRate: currencyChoice.exchangeRate }
    : input
  // Settings-driven style → the exact same CSS in print and on-screen preview.
  const css = printPageCss(paperSize, printInput.style)
  return printHtmlDocument(buildSaleInvoiceHtml(printInput, paperSize), printInput.invoiceNo || 'Invoice', { paperSize, css })
}

/**
 * Reprint input from a stored sale record (movement/history dialogs).
 * Uses the record's currency/exchange-rate snapshot — never the shop's live
 * rate — so historical reprints show the amounts as sold.
 */
export function saleInvoicePrintInputFromRecord(
  record: Record<string, unknown>,
  shopName: string,
): SaleInvoicePrintInput {
  const items = Array.isArray(record.items) ? record.items as Array<Record<string, unknown>> : []
  const currency = String(record.currency || 'USD')
  return {
    shopName,
    invoiceNo: String(record.invoiceNo ?? record.saleNo ?? ''),
    dateLabel: formatDateTime(record.date),
    customerName: String(record.customer ?? ''),
    cashier: String(record.cashier ?? ''),
    currency,
    // Stored snapshot: print in the sale's own currency/rate.
    displayCurrency: String(record.displayCurrency || currency),
    exchangeRate: Number(record.exchangeRate || 0) || undefined,
    lines: items.map(item => ({
      name: String(item.name ?? ''),
      // Stored base quantity → entered quantity in the selected sale UOM.
      quantity: uomDisplayQuantity(Number(item.quantity || 0), toNumber(item.uomFactor ?? item.uom_factor)),
      uomCode: item.uomCode ?? item.uom_code ? String(item.uomCode ?? item.uom_code) : undefined,
      unitPrice: uomDisplayUnitPrice(Number(item.price ?? item.unitPrice ?? 0), toNumber(item.uomFactor ?? item.uom_factor)),
      lineTotal: item.total == null && item.lineTotal == null ? undefined : Number(item.total ?? item.lineTotal),
      height: Number(item.height || 0) || undefined,
      width: Number(item.width || 0) || undefined,
      areaM2: Number(item.areaM2 ?? item.area_m2 ?? 0) || undefined,
    })),
    deliveryPrice: Number(record.deliveryPrice ?? 0),
    subtotalAmount: record.subtotal == null ? undefined : Number(record.subtotal),
    totalAmount: record.grandTotal == null && record.total == null ? undefined : Number(record.grandTotal ?? record.total),
    previousDebtAmount: Number(record.previousDebtAmount ?? 0),
    depositAmount: Number(record.depositAmount ?? record.deposit ?? 0),
    outstandingAmount: Number(record.remaining ?? record.outstandingAmount ?? 0),
    customerAddress: String(record.customerAddress ?? record.customer_address ?? '') || undefined,
    customerPhone: String(record.customerPhone ?? record.customer_phone ?? '') || undefined,
    notes: record.footer ? [String(record.footer)] : undefined,
  }
}

/**
 * Reprint input from a sale receipt payload (GET receipt of a sale /
 * movement invoice). Same snapshot rule as `saleInvoicePrintInputFromRecord`.
 */
export function saleReceiptPrintInput(
  receipt: SaleReceipt,
  shopName: string,
): SaleInvoicePrintInput {
  return {
    shopName,
    invoiceNo: receipt.invoiceNo || receipt.saleNo,
    dateLabel: formatDate(receipt.date),
    customerName: receipt.customer,
    cashier: receipt.cashier,
    currency: receipt.currency || 'USD',
    displayCurrency: receipt.currency || 'USD',
    exchangeRate: Number(receipt.exchangeRate || 0) || undefined,
    lines: receipt.items.map(item => ({
      name: item.name,
      // Stored base quantity → entered quantity in the selected sale UOM.
      quantity: uomDisplayQuantity(Number(item.quantity || 0), item.uomFactor),
      uomCode: item.uomCode,
      unitPrice: uomDisplayUnitPrice(Number(item.unitPrice || 0), item.uomFactor),
      lineTotal: item.total,
      height: Number(item.height || 0) || undefined,
      width: Number(item.width || 0) || undefined,
      areaM2: Number(item.areaM2 ?? 0) || undefined,
    })),
    deliveryPrice: Number(receipt.deliveryPrice || 0),
    subtotalAmount: receipt.subtotal,
    totalAmount: receipt.total,
    previousDebtAmount: 0,
    // `deposit` is the amount paid at checkout; fall back to paidAmount for
    // receipts that only carry the aggregate paid figure.
    depositAmount: Number(receipt.deposit || receipt.paidAmount || 0),
    outstandingAmount: Number(receipt.remaining || 0),
    customerAddress: receipt.customerAddress,
    customerPhone: receipt.customerPhone,
    notes: receipt.notes ? [receipt.notes] : undefined,
  }
}

import { escapeHtml, printHtmlDocument, printPageCss, type PrintPaperSize } from '~/utils/print/html'
import { buildLetterheadHtml } from '~/utils/print/letterhead'
import { printDocColgroup, printDocFillerRow, printDocHeadRow, printDocNote, printDocMeta, printDocSignatures } from '~/utils/print/document'
import { formatDate, formatNumber } from '~/utils/format/format-service'
import { purchaseBilledQuantity, purchaseEnteredQuantity } from '~/utils/stock/purchase-amounts'
import { multiplyDecimalSafe } from '~/utils/stock/numbers'

/**
 * Bilingual Khmer/English A4 purchase document (docs/04 Purchase Report
 * print contract). Built on the shared print chrome — the same letterhead,
 * meta block, lines grid, totals and signatures the POS invoice uses —
 * with purchase-specific labels. Amounts come from the stored purchase
 * report rows: the historical snapshot, never a recomputation from
 * current costs or the live exchange rate.
 */

export type PurchasePrintLine = {
  name: string
  quantity: number
  unitPrice: number
  height?: number
  width?: number
  areaM2?: number
  /** Saved base quantity and amount take precedence on historical reprints. */
  billedQuantity?: number
  lineTotal?: number
}

export type PurchasePrintInput = {
  shopName: string
  logoUrl?: string
  businessAddress?: string
  businessDescription?: string
  businessPhone?: string
  purchaseNo: string
  dateLabel: string
  supplier: string
  currency: string
  /** Historical document rate (KHR per 1 USD) for the riel equivalent. */
  exchangeRate?: number
  reference?: string
  user?: string
  lines: PurchasePrintLine[]
  tax?: number
  paidAmount?: number
  note?: string
}

function dimensionCell(value: number | undefined): string {
  if (value == null || !Number.isFinite(value) || value === 0) return ''
  return formatNumber(value, { maximumFractionDigits: 4 })
}

/** A4 purchase document HTML (one section; filler rows keep the page full). */
export function buildPurchaseDocumentHtml(
  input: PurchasePrintInput,
): string {
  const currency = input.currency || 'USD'
  const exchangeRate = Number(input.exchangeRate || 0)
  const money = (value: number) => formatPrintMoney(value, currency)
  const amount = (line: PurchasePrintLine) => line.lineTotal
    ?? multiplyDecimalSafe(line.billedQuantity ?? purchaseBilledQuantity(line), line.unitPrice, 2)

  const lineRows = input.lines.map((line, index) => `
    <tr>
      <td class="num">${index + 1}</td>
      <td class="product">${escapeHtml(line.name)}</td>
      <td class="num center">${dimensionCell(line.height)}</td>
      <td class="num center">${dimensionCell(line.width)}</td>
      <td class="num center">${dimensionCell(line.areaM2)}</td>
      <td class="num center">${escapeHtml(formatNumber(line.quantity, { maximumFractionDigits: 4 }))}</td>
      <td class="num center">${money(line.unitPrice)}</td>
      <td class="num">${money(amount(line))}</td>
    </tr>`).join('')

  const subtotal = input.lines.reduce((sum, line) => sum + amount(line), 0)
  const tax = Math.max(0, Number(input.tax || 0))
  const total = subtotal + tax
  const paid = Math.max(0, Number(input.paidAmount || 0))
  const outstanding = Math.max(0, total - paid)
  // KHR equivalent under the frozen document rate (never the live rate).
  const showKhr = currency !== 'KHR' && exchangeRate > 0

  const letterhead = buildLetterheadHtml({ ...input, businessName: input.shopName })

  const body = `
  <section class="invoice-page purchase-document last">
    ${letterhead}
    <p class="title">ប័ណ្ណទិញទំនិញ / PURCHASE</p>
    ${printDocMeta(
      [
        { label: 'អ្នកផ្គត់ផ្គង់ / Supplier', value: input.supplier || '—' },
        { label: 'លេខឯកសារ / Document No', value: input.purchaseNo },
        { label: 'កាលបរិច្ឆេទ / Date', value: input.dateLabel },
      ],
      [
        { label: 'លេខយោង / Reference', value: input.reference || '—' },
        { label: 'អ្នកទិញ / Purchaser', value: input.user || '—' },
        { label: 'រយៈពេល / Currency', value: currency },
      ],
    )}
    <table class="lines">
      ${printDocColgroup(['4.5%', '46.5%', '6.5%', '6.5%', '6.5%', '6.5%', '8%', '15%'])}
      <thead>
        ${printDocHeadRow([
          { label: 'លេខ', sub: 'No' },
          { label: 'ការពិពណ៌នា', sub: 'Description' },
          { label: 'កំពស់', sub: 'Height' },
          { label: 'ទទឹង', sub: 'Width' },
          { label: 'm²' },
          { label: 'ចំនួន', sub: 'Qty', align: 'num' },
          { label: 'តម្លៃរាយ', sub: 'Unit Cost', align: 'num' },
          { label: 'សរុប', sub: 'Amount', align: 'num' },
        ])}
      </thead>
      <tbody>
        ${lineRows}
        ${printDocFillerRow(8)}
      </tbody>
    </table>
    ${printDocNote('សម្គាល់ឯកសារ / Document note', input.note || '')}
    <div class="doc-footer">
      <div class="inv-footer-row">
        <div class="inv-thanks"></div>
        <table class="inv-summary">
          ${tax > 0 ? `<tr><td class="label">សរុបរង / Subtotal</td><td class="num">${money(subtotal)}</td></tr>
        <tr><td class="label">ពន្ធ / Tax</td><td class="num">${money(tax)}</td></tr>` : ''}
          <tr><td class="label">សរុប / Total (${escapeHtml(currency)})</td><td class="num">${money(total)}</td></tr>
          <tr><td class="label">បង់ហើយ / Paid</td><td class="num">${money(paid)}</td></tr>
          <tr><td class="label">សល់ / Balance</td><td class="num">${money(outstanding)}</td></tr>
          ${showKhr ? `<tr class="grand"><td class="label">សរុបជារៀល<small>Total in KHR</small></td><td class="num">${formatPrintMoney(total * exchangeRate, 'KHR')}</td></tr>` : ''}
        </table>
      </div>
      ${printDocSignatures([
        "ហត្ថលេខា និងឈ្មោះ:អ្នកផ្គត់ផ្គង់ / Supplier's Signature & Name",
        "ហត្ថលេខា និងឈ្មោះ:អ្នកទិញ / Purchaser's Signature & Name",
      ])}
    </div>
  </section>`

  return body
}

function formatPrintMoney(value: number, currency: string): string {
  const amount = Number.isFinite(value) ? value : 0
  const formatted = currency === 'KHR'
    ? formatNumber(Math.round(amount), { maximumFractionDigits: 0 })
    : formatNumber(amount, { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  return `${formatted} ${currency}`
}

/** Print the A4 purchase document (browser print preview; PDF via print-to-PDF). */
export function printPurchaseDocument(
  input: PurchasePrintInput,
  paperSize: PrintPaperSize = 'A4',
): Promise<void> {
  return printHtmlDocument(
    buildPurchaseDocumentHtml(input),
    input.purchaseNo || 'Purchase',
    { paperSize, css: printPageCss(paperSize) },
  )
}

/** Print input from a stored Purchase Report row (historical snapshot). */
export function purchasePrintInputFromRecord(
  record: Record<string, unknown>,
  shopName: string,
  businessAddress = '',
  businessPhone = '',
  logoUrl = '',
  businessDescription = '',
): PurchasePrintInput {
  const items = Array.isArray(record.items) ? record.items as Array<Record<string, unknown>> : []
  return {
    shopName,
    logoUrl,
    businessAddress,
    businessDescription,
    businessPhone,
    purchaseNo: String(record.purchaseNo ?? ''),
    dateLabel: formatDate(record.date ?? record.createdAt),
    supplier: String(record.supplier ?? ''),
    currency: String(record.currency || 'USD'),
    exchangeRate: Number(record.exchangeRate || 0) || undefined,
    user: String(record.user ?? ''),
    lines: items.map(item => ({
      name: String(item.name ?? ''),
      quantity: purchaseEnteredQuantity(item.quantity, item.areaM2),
      billedQuantity: Number(item.quantity || 0),
      lineTotal: item.total == null ? undefined : Number(item.total),
      unitPrice: Number(item.price ?? item.unitPrice ?? 0),
      height: Number(item.height || 0) || undefined,
      width: Number(item.width || 0) || undefined,
      areaM2: Number(item.areaM2 ?? 0) || undefined,
    })),
    tax: Number(record.tax || 0) || undefined,
    paidAmount: Number(record.paidAmount ?? 0) || undefined,
    note: String(record.note ?? ''),
  }
}

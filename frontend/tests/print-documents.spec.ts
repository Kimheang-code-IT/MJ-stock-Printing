import { describe, expect, it, beforeEach } from 'vitest'
import {
  configureFormats,
  DEFAULT_FORMAT_CONFIG,
} from '../app/utils/format/format-service'
import { escapeHtml, PRINT_IFRAME_SIZES, printPageCss } from '../app/utils/print/html'
import { buildSaleInvoiceHtml, saleReceiptPrintInput, INVOICE_NOTES } from '../app/utils/print/invoice'

/** Intl may insert NBSP between currency code and amount — normalize for assertions. */
const normalize = (html: string) => html.replace(/\u00A0/g, ' ')

describe('print documents', () => {
  beforeEach(() => {
    configureFormats(DEFAULT_FORMAT_CONFIG)
  })

  it('escapes HTML in print values', () => {
    expect(escapeHtml('<script>alert(1)</script>')).toBe('&lt;script&gt;alert(1)&lt;/script&gt;')
  })

  it('converts the USD grand total into KHR using the saved rate and fixed invoice terms', () => {
    const html = buildSaleInvoiceHtml({ shopName: 'MJ Test', invoiceNo: 'INV-FX', dateLabel: '2026-11-28',
      customerName: 'Customer', cashier: 'Seller', currency: 'USD', exchangeRate: 4000,
      lines: [{ name: 'Job', quantity: 1, unitPrice: 2000 }], depositAmount: 200, outstandingAmount: 1800,
      previousDebtAmount: 0, notes: ['Variable receipt footer must not replace approved terms'] })
    expect(normalize(html)).toContain('8,000,000៛')
    expect(normalize(html)).toContain('1 USD = 4,000 KHR')
    expect(html).not.toContain('Variable receipt footer')
    for (const note of INVOICE_NOTES) expect(html).toContain(note)
  })

  it('does not show an unconverted riel total when a legacy USD rate is unknown', () => {
    const html = buildSaleInvoiceHtml({ shopName: 'MJ Test', invoiceNo: 'INV-OLD', dateLabel: '2026-11-28',
      customerName: 'Customer', cashier: 'Seller', currency: 'USD', exchangeRate: 1,
      lines: [{ name: 'Job', quantity: 1, unitPrice: 2000 }], depositAmount: 200, outstandingAmount: 1800,
      previousDebtAmount: 0 })
    expect(html).not.toContain('Total in KHR')
  })

  it('uses saved receipt totals and line amounts consistently for checkout and reprints', () => {
    const input = saleReceiptPrintInput({
      saleId: 's1', saleNo: 'INV-1', invoiceNo: 'INV-1', date: '2026-11-27', customer: 'Customer', cashier: 'Seller',
      paymentMethod: 'CASH', note: '', currency: 'USD', exchangeRate: 4100,
      items: [{ name: 'Saved item', quantity: 3, unitPrice: 7, total: 19.99 }],
      subtotal: 19.99, deliveryPrice: 0, deposit: 5, total: 19.99, paidAmount: 5, remaining: 14.99,
    }, 'MJ Test')
    const html = buildSaleInvoiceHtml(input)
    expect(html).toContain('$19.99')
    expect(html).toContain('$14.99')
    expect(html).not.toContain('$21.00')
    expect(html).not.toMatch(/NaN|Infinity|#VALUE!/)
  })

  it('reserves extra sheets for wrapped descriptions and prints every line once', () => {
    const lines = Array.from({ length: 25 }, (_, i) => ({ name: `Item-${i}: ${'Long description '.repeat(10)}`, quantity: 1, unitPrice: 1 }))
    const html = buildSaleInvoiceHtml({ shopName: 'MJ Test', invoiceNo: 'INV-LONG', dateLabel: '2026-11-27',
      customerName: 'Customer', cashier: 'Seller', currency: 'USD', lines, previousDebtAmount: 0, depositAmount: 0, outstandingAmount: 25 })
    expect((html.match(/class="invoice-page/g) || []).length).toBeGreaterThan(2)
    for (const line of lines) expect(html.split(line.name).length - 1).toBe(1)
    expect(html.split('class="inv-summary"').length - 1).toBe(1)
  })

  it('fills page 1 first and shows the invoice header only once', () => {
    const lines = Array.from({ length: 25 }, (_, i) => ({ name: `Item-${i}: ${'Long description '.repeat(10)}`, quantity: 1, unitPrice: 1 }))
    const html = buildSaleInvoiceHtml({ shopName: 'MJ Test', invoiceNo: 'INV-LONG', dateLabel: '2026-11-27',
      customerName: 'Customer', cashier: 'Seller', currency: 'USD', lines, previousDebtAmount: 0, depositAmount: 0, outstandingAmount: 25 })
    // The letterhead + customer/seller info block render ONLY on page 1.
    expect((html.match(/class="inv-letterhead"/g) || []).length).toBe(1)
    expect((html.match(/class="inv-info"/g) || []).length).toBe(1)
    // First sheet carries its full row budget (sequential fill, no balancing):
    // 25 long lines × weight 5 → page 1 packs 6 lines (30 grid rows).
    const sections = html.split('<section')
    expect(sections[1]).toContain('Item-5:')
    expect(sections[1]).not.toContain('Item-6:')
    // No page-number labels anywhere.
    expect(html).not.toContain('page-number')
    // Multi-page invoices never pad sheets with blank free-space rows.
    expect(html).not.toContain('data-filler-rows')
  })

  it('moves totals, notes and signatures to a new page when products fill the paper', () => {
    const lines = Array.from({ length: 22 }, (_, i) => ({ name: `Product ${i}`, quantity: 1, unitPrice: 100 }))
    const html = buildSaleInvoiceHtml({ shopName: 'MJ Test', invoiceNo: 'INV-SIG', dateLabel: '2026-11-29',
      customerName: 'Customer', cashier: 'Seller', currency: 'USD', lines, previousDebtAmount: 0, depositAmount: 0, outstandingAmount: 2200 })
    const sections = html.split('<section')
    // Two sheets: page 1 = products only; page 2 = totals + notes + signatures.
    expect((html.match(/class="invoice-page/g) || []).length).toBe(2)
    expect(sections[1]).not.toContain('class="inv-summary"')
    expect(sections[1]).not.toContain('Customer&#39;s Signature')
    expect(sections[2]).toContain('class="inv-summary"')
    expect(sections[2]).toContain('Customer&#39;s Signature')
    expect(sections[2]).toContain("Seller&#39;s Signature")
    // The signature sheet stretches its remaining rows down to the footer.
    expect(sections[2]).toMatch(/data-filler-rows="[1-9]/)
  })

  it('uses A4 page CSS and iframe size by default and when A4 is chosen', () => {
    const css = printPageCss('A4')
    expect(css).toContain('@page { size: A4 portrait; margin: 5mm; }')
    expect(css).toContain('font-family: "Hanuman", "Khmer OS Content", "Khmer OS", "Noto Sans Khmer", sans-serif')
    // Offline printing: the bundled OFL font is embedded via local @font-face,
    // never a remote Google Fonts request.
    expect(css).toContain('url("/fonts/Hanuman-Regular.ttf")')
    expect(css).toContain('url("/fonts/Hanuman-Bold.ttf")')
    expect(css).not.toContain('fonts.googleapis.com')
    expect(css).toContain('font-size: 13px')
    expect(css).toContain('.meta')
    expect(css).toContain('font-size: 16px')
    expect(css).toContain('font-size: 20px')
    expect(css).toContain('.meta p')
    expect(css).toContain('font-weight: 700')
    expect(css).toContain('table.lines')
    expect(css).toContain('border: 0.5px solid #000')
    expect(css).toContain('text-decoration: underline')
    expect(css).toContain('table.inv-summary')
    expect(css).toContain('.col-product { width: 46.5%; }')
    expect(css).toContain('.col-height { width: 6.5%; }')
    expect(css).toContain('.col-width { width: 6.5%; }')
    expect(css).toContain('.col-area { width: 6.5%; }')
    expect(css).toContain('th.num { text-align: center; }')
    expect(css).toContain('tr.empty.stretch td')
    expect(css).toContain('table.inv-summary td.num')
    expect(css).toContain('.inv-letterhead')
    expect(PRINT_IFRAME_SIZES.A4).toEqual({ width: '210mm', height: '297mm' })
  })

  it('builds a bilingual sale invoice with lines and totals', () => {
    const html = buildSaleInvoiceHtml({
      shopName: 'Demo Shop',
      invoiceNo: 'INV-000001',
      dateLabel: '07/09/26 22:10',
      customerName: 'Ph Yoeun Sokhon',
      cashier: 'admin',
      currency: 'USD',
      lines: [{
        name: 'Little Bio <Peach>',
        quantity: 2,
        unitPrice: 3.15,
        discountPercent: 0,
      }],
      deliveryPrice: 0,
      previousDebtAmount: 0,
      depositAmount: 0,
      outstandingAmount: 6.3,
    })
    expect(html).toContain('<span>វិក្កយបត្រ</span><span>INVOICE</span>')
    expect(html).toContain('Demo Shop')
    expect(html).not.toContain('Yoeun Sokhon Pharmacy')
    expect(html).toContain('INV-000001')
    expect(html).toContain('Ph Yoeun Sokhon')
    expect(html).toContain('ឈ្មោះសហគ្រាស ឬអតិថិជន:<small>Enterprise name/Customer:</small>')
    expect(html).toContain('ល.រ')
    expect(html).toContain('<th class="center">No</th>')
    expect(html).toContain('បរិយាយមុខទំនិញ ឬសេវាកម្ម')
    expect(html).toContain('<th>Description of Goods or Services</th>')
    expect(html).toContain('<th class="num center">Height</th>')
    expect(html).toContain('<th class="num center">Width</th>')
    expect(html).toContain('<th class="num center">m²</th>')
    expect(html).toContain('Little Bio &lt;Peach&gt;')
    expect(html).toContain('សរុបបូកបញ្ចូល<small>Total (USD)</small>')
    expect(html).toContain('ប្រាក់កក់<small>Deposit</small>')
    expect(html).toContain('នៅខ្វះ<small>Balance</small>')
    expect(html).toContain('table class="lines"')
    expect(html).toContain('table class="inv-summary"')
    expect(html).toContain('tr class="empty stretch"')
    expect(html).toContain('class="line"')
    expect(html).toContain("Customer&#39;s Signature &amp; Name")
    expect(html).toContain("Seller&#39;s Signature &amp; Name")
  })

  it('prints sold-by-area dimensions and the derived m²', () => {
    const html = buildSaleInvoiceHtml({
      shopName: 'Demo Shop',
      invoiceNo: 'INV-000009',
      dateLabel: '07/09/26 22:10',
      customerName: 'Walk-in',
      cashier: 'admin',
      currency: 'USD',
      lines: [{
        name: 'Glass panel',
        quantity: 6,
        height: 2,
        width: 3,
        areaM2: 6,
        unitPrice: 4,
        discountPercent: 0,
      }],
      deliveryPrice: 0,
      previousDebtAmount: 0,
      depositAmount: 0,
      outstandingAmount: 24,
    })
    expect(html).toContain('Glass panel')
    // Height 2, Width 3 → m² column = height × width × Qty = 6 and the
    // Qty column shows the piece count (1).
    expect((html.match(/>2</g) || []).length).toBeGreaterThan(0)
    expect((html.match(/>3</g) || []).length).toBeGreaterThan(0)
    expect((html.match(/>6</g) || []).length).toBeGreaterThanOrEqual(1)
    expect(html).toContain('$24.00')
  })

  it('prints in the record currency when no print-currency choice is made', () => {
    const html = buildSaleInvoiceHtml({
      shopName: 'Demo Shop',
      invoiceNo: 'INV-000001',
      dateLabel: '07/09/26 22:10',
      customerName: 'Walk-in',
      cashier: 'admin',
      currency: 'USD',
      lines: [{ name: 'Glove', quantity: 2, unitPrice: 3.15, discountPercent: 0 }],
      deliveryPrice: 0,
      previousDebtAmount: 0,
      depositAmount: 0,
      outstandingAmount: 6.3,
    })
    expect(html).toContain('$6.30')
    expect(html).not.toContain('Exchange rate')
  })

  it('converts invoice amounts to KHR using the chosen exchange rate', () => {
    const input = {
      shopName: 'Demo Shop',
      invoiceNo: 'INV-000001',
      dateLabel: '07/09/26 22:10',
      customerName: 'Walk-in',
      cashier: 'admin',
      currency: 'USD',
      lines: [{ name: 'Glove', quantity: 2, unitPrice: 3.15, discountPercent: 0 }],
      deliveryPrice: 0,
      previousDebtAmount: 0,
      depositAmount: 0,
      outstandingAmount: 6.3,
      displayCurrency: 'KHR',
      exchangeRate: 4100,
    }
    const html = buildSaleInvoiceHtml(input)
    // Line amount: 2 × $3.15 = $6.30 → ៛25,830 (whole riel, no decimals)
    expect(normalize(html)).toContain('25,830៛')
    // Outstanding: $6.30 → ៛25,830
    expect(normalize(html)).toContain('25,830៛')
    // Rate stated at the bottom of the totals summary (small informational row)
    expect(html).toContain('អត្រាប្តូរប្រាក់<small>Exchange rate</small>')
    expect(html).toContain('tr class="rate"')
    expect(normalize(html)).toContain('1 USD = 4,100 KHR')
  })

  it('keeps USD printing when the sale is recorded in KHR and printed as USD', () => {
    const html = buildSaleInvoiceHtml({
      shopName: 'Demo Shop',
      invoiceNo: 'INV-000002',
      dateLabel: '07/09/26 22:10',
      customerName: 'Walk-in',
      cashier: 'admin',
      currency: 'KHR',
      lines: [{ name: 'Glove', quantity: 1, unitPrice: 12345, discountPercent: 0 }],
      deliveryPrice: 0,
      previousDebtAmount: 0,
      depositAmount: 0,
      outstandingAmount: 12345,
      displayCurrency: 'USD',
      exchangeRate: 4100,
    })
    // 12,345 riel ÷ 4,100 = $3.01 (rounded to cents)
    expect(normalize(html)).toContain('$3.01')
    expect(normalize(html)).toContain('12,345៛')
    expect(normalize(html)).not.toContain('50,614,500៛')
    expect(normalize(html)).toContain('1 USD = 4,100 KHR')
  })
})

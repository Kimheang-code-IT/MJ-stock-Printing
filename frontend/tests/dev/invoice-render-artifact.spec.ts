import { writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, it } from 'vitest'
import { configureFormats, DEFAULT_FORMAT_CONFIG } from '../../app/utils/format/format-service'
import { buildPrintDocumentHtml, printPageCss } from '../../app/utils/print/html'
import { buildSaleInvoiceHtml } from '../../app/utils/print/invoice'
import { buildPurchaseDocumentHtml } from '../../app/utils/print/purchase'

/**
 * Development artifact generator (not a functional test): renders the current
 * invoice implementation to output/playwright/ so the A4 output can be
 * visually compared with invoice.png. Run with:
 *   pnpm vitest run tests/dev/invoice-render-artifact.spec.ts
 */
describe('invoice render artifact', () => {
  it('writes the current invoice document', () => {
    configureFormats(DEFAULT_FORMAT_CONFIG)
    const input = {
      shopName: 'អេម ជេ ព្រីនធីង',
      invoiceNo: 'RBL-000003',
      dateLabel: '22/11/2026',
      customerName: 'MOEURN SAMNANG',
      cashier: 'Sokha',
      currency: 'USD',
      lines: [
        { name: 'អឺរ៉ូព្រីនធីង', quantity: 5, unitPrice: 4, height: undefined, width: undefined, areaM2: 5 },
        { name: 'អេឡត្រូនិច', quantity: 1, unitPrice: 1.5 },
      ],
      deliveryPrice: 0,
      previousDebtAmount: 0,
      depositAmount: 0,
      outstandingAmount: 21.5,
      businessAddress: '# 168, Street 11, New World Borey, National Road No. 03, Project 01, Phnom Penh',
      businessPhone: '+855 081 99 25 15 / 096 20 21 233',
      businessDescription: 'សេវាកម្មបោះពុម្ព និងរចនា\nPrinting & Design Services',
      exchangeRate: 4000,
      customerPhone: '(+855) 96 732 2225',
    }
    const html = buildSaleInvoiceHtml(input, 'A4')
    // For the standalone artifact, point @font-face at the local files so the
    // screenshot does not need a server; the app itself uses same-origin paths.
    const fontRoot = resolve(__dirname, '../../public/fonts').replaceAll('\\', '/')
    const css = printPageCss('A4')
      .replaceAll('/fonts/Hanuman-Regular.ttf', `file:///${encodeURI(fontRoot)}/Hanuman-Regular.ttf`)
      .replaceAll('/fonts/Hanuman-Bold.ttf', `file:///${encodeURI(fontRoot)}/Hanuman-Bold.ttf`)
    const document = buildPrintDocumentHtml(html, { title: 'RBL-000003', paperSize: 'A4', css })
      .replaceAll('src="/logo.png"', `src="file:///${encodeURI(fontRoot)}/../logo.png"`)
    const artifactDir = resolve(__dirname, '../../output/playwright')
    writeFileSync(resolve(artifactDir, 'invoice-current.html'), document)
    for (const [name, count, description] of [['multi', 60, 'Sample item'], ['long', 25, 'Long description '.repeat(10)]] as const) {
      const variant = buildPrintDocumentHtml(buildSaleInvoiceHtml({
        ...input,
        lines: Array.from({ length: count }, (_, index) => ({ name: `${index + 1}. ${description}`, quantity: 1, unitPrice: 1 })),
        outstandingAmount: count,
      }), { title: `Invoice ${name}`, css })
        .replaceAll('src="/logo.png"', `src="file:///${encodeURI(fontRoot)}/../logo.png"`)
      writeFileSync(resolve(artifactDir, `invoice-${name}.html`), variant)
    }
    for (const count of [2, 65]) {
      const purchase = buildPrintDocumentHtml(buildPurchaseDocumentHtml({
        shopName: input.shopName,
        logoUrl: `file:///${encodeURI(fontRoot)}/../logo.png`,
        businessDescription: input.businessDescription,
        businessAddress: input.businessAddress,
        businessPhone: input.businessPhone,
        purchaseNo: `STI-PORTRAIT-${count}`,
        dateLabel: input.dateLabel,
        supplier: 'Sample supplier',
        currency: 'USD',
        exchangeRate: input.exchangeRate,
        paidAmount: count,
        lines: Array.from({ length: count }, (_, i) => ({
          name: `Purchase line ${i + 1}: សេវាកម្មបោះពុម្ព`, quantity: 1, unitPrice: 10,
        })),
        note: 'Sample purchase document',
      }), { title: `Purchase ${count}`, css })
      writeFileSync(resolve(artifactDir, `purchase-portrait-${count}.html`), purchase)
    }
  })
})

import { describe, expect, it } from 'vitest'
import {
  buildPurchaseDocumentHtml,
  purchasePrintInputFromRecord,
  type PurchasePrintInput,
} from '../app/utils/print/purchase'

/** A4 purchase document (docs/04): bilingual labels, snapshot amounts,
 *  KHR equivalent under the frozen rate, shared signature blocks. */

function sampleInput(overrides: Partial<PurchasePrintInput> = {}): PurchasePrintInput {
  return {
    shopName: 'MJ Printing',
    purchaseNo: 'STI-000001',
    dateLabel: '2026-11-22',
    supplier: 'Paper Supplier',
    currency: 'USD',
    exchangeRate: 4100,
    lines: [
      { name: 'A4 Paper Ream', quantity: 2, unitPrice: 10 },
      { name: 'Banner (m²)', quantity: 3.5, unitPrice: 5, areaM2: 3.5 },
    ],
    tax: 0,
    paidAmount: 20,
    note: 'Delivered in the morning',
    ...overrides,
  }
}

describe('purchase A4 print', () => {
  it('renders the bilingual title, supplier and document number', () => {
    const html = buildPurchaseDocumentHtml(sampleInput())
    expect(html).toContain('ប័ណ្ណទិញទំនិញ / PURCHASE')
    expect(html).toContain('STI-000001')
    expect(html).toContain('Paper Supplier')
    expect(html).toContain('MJ Printing')
  })

  it('shows line amounts from the stored snapshot, never recomputed prices', () => {
    const html = buildPurchaseDocumentHtml(sampleInput())
    expect(html).toContain('A4 Paper Ream')
    expect(html).toContain('20.00 USD')
    expect(html).toContain('17.50 USD')
    expect(html).toContain('37.50 USD')
  })

  it('shows paid, balance and the KHR equivalent under the frozen rate', () => {
    const html = buildPurchaseDocumentHtml(sampleInput())
    expect(html).toContain('20.00 USD')
    expect(html).toContain('17.50 USD') // balance 37.50 - 20
    expect(html).toContain('Total in KHR')
    expect(html).toContain('153,750 KHR')
  })

  it('omits the KHR row for KHR documents and the tax row when zero', () => {
    const html = buildPurchaseDocumentHtml(sampleInput({ currency: 'KHR', exchangeRate: undefined }))
    expect(html).not.toContain('Total in KHR')
    expect(html).not.toContain('ពន្ធ / Tax')
  })

  it('builds the print input from a stored Purchase Report row', () => {
    const input = purchasePrintInputFromRecord({
      purchaseNo: 'STI-000002',
      date: '2026-11-21T10:00:00Z',
      supplier: 'Supplier B',
      currency: 'USD',
      exchangeRate: 4100,
      note: 'note text',
      tax: 2,
      paidAmount: 5,
      items: [
        { name: 'Ink', quantity: 1, price: 12.5 },
      ],
    }, 'MJ Printing')
    expect(input.purchaseNo).toBe('STI-000002')
    expect(input.supplier).toBe('Supplier B')
    expect(input.lines[0]?.name).toBe('Ink')
    expect(input.lines[0]?.unitPrice).toBe(12.5)
    expect(input.tax).toBe(2)
    expect(input.paidAmount).toBe(5)
    expect(input.note).toBe('note text')
  })

  it('keeps the signature blocks for supplier and purchaser', () => {
    const html = buildPurchaseDocumentHtml(sampleInput())
    expect(html).toContain('Supplier&#39;s Signature')
    expect(html).toContain('Purchaser&#39;s Signature')
    expect(html).not.toContain('&amp;#39;')
  })
})

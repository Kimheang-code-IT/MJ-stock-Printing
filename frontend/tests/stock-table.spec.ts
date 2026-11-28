import { describe, expect, it } from 'vitest'
import { stockModules } from '../app/config/stock-modules'
import { printSaleInvoice } from '../app/utils/print/invoice'

/** Print controls: A4 is the only invoice paper size. */

describe('print controls (POS + reprint entry points)', () => {
  it('prints on A4 through the shared invoice builder', async () => {
    const input = {
      shopName: 'Demo Shop',
      invoiceNo: 'INV-000020',
      dateLabel: '10/09/26 10:00',
      customerName: 'Walk-in',
      cashier: 'admin',
      currency: 'USD',
      lines: [{ name: 'Glove', quantity: 1, unitPrice: 1, discountPercent: 0 }],
      deliveryPrice: 0,
      previousDebtAmount: 0,
      depositAmount: 0,
      outstandingAmount: 1,
    }
    // Node env: document is undefined → print resolves without DOM work.
    await expect(printSaleInvoice(input, 'A4')).resolves.toBeUndefined()
  })
})

describe('stock table (spec §2.1.5 — no SKU / product code / barcode columns)', () => {
  const products = stockModules.find(module => module.collection === 'products')!

  it('shows exactly the approved stock columns in order', () => {
    const keys = products.columns.map(column => column.key)
    expect(keys).toEqual([
      'imageUrl',
      'name',
      'category',
      'brand',
      'quantity',
      'openingStock',
      'stockInQty',
      'stockOutQty',
      'damageQty',
      'costPrice',
      'salePrice',
    ])
  })

  it('never exposes SKU / product code / barcode as a user-facing column or field', () => {
    const keys = products.columns.map(column => column.key)
    expect(keys).not.toContain('code')
    expect(keys).not.toContain('sku')
    expect(keys).not.toContain('barcode')
    const fields = products.fields.map(field => field.key)
    expect(fields).not.toContain('code')
    expect(fields).not.toContain('sku')
    expect(fields).not.toContain('barcode')
  })

  it('drops the status / barcode / nearest-expiry columns (no activate/deactivate flow)', () => {
    const keys = products.columns.map(column => column.key)
    expect(keys).not.toContain('barcode')
    expect(keys).not.toContain('expiryDate')
    expect(keys).not.toContain('status')
  })
})

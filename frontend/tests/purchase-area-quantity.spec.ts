import { describe, expect, it } from 'vitest'
import { purchaseAreaM2, purchaseBilledQuantity, purchaseEnteredQuantity } from '../app/utils/stock/purchase-amounts'
import { multiplyDecimalSafe } from '../app/utils/stock/numbers'
import { buildPurchaseEditLines } from '../app/utils/reports/returns'
import { buildPurchaseDocumentHtml, purchasePrintInputFromRecord } from '../app/utils/print/purchase'
import { lineBilledQuantity, setLineDimensions, type PosCartLine } from '../app/utils/pos/cart'

describe('manual purchase Qty with area pricing', () => {
  it('keeps POS Qty unchanged while dimensions are entered or cleared', () => {
    const line: PosCartLine = { productId: 'p', name: 'Banner', quantity: 3, pieces: 3,
      unitPrice: 10, availableStock: 100, imageUrl: null }
    setLineDimensions(line, 1.2345, undefined)
    expect(line.quantity).toBe(3)
    setLineDimensions(line, 1.2345, 0.5)
    expect(line.quantity).toBe(3)
    expect(lineBilledQuantity(line)).toBe(1.8519)
    setLineDimensions(line, undefined, 0.5)
    expect(line.quantity).toBe(3)
  })
  it('bills m² × entered Qty, retaining exact decimal rounding', () => {
    const line = { height: 1.2345, width: 2.5, quantity: 2.5 }
    expect(purchaseAreaM2(line)).toBe(3.0863)
    expect(line.quantity).toBe(2.5)
    expect(purchaseBilledQuantity(line)).toBe(7.7158)
    expect(multiplyDecimalSafe(purchaseBilledQuantity(line), 10, 2)).toBe(77.16)
    expect(purchaseBilledQuantity({ quantity: 3.25 })).toBe(3.25)
  })

  it('reloads entered Qty instead of multiplying saved base quantity twice', () => {
    const doc = { id: 'purchase', items: [{ id: 'line', productId: 'p', name: 'Banner', quantity: 24,
      height: 2, width: 3, areaM2: 6, price: 5, total: 120 }] }
    const line = buildPurchaseEditLines(doc)[0]!
    expect(line.quantity).toBe(4)
    expect(purchaseBilledQuantity(line)).toBe(24)
    expect(line.amount).toBe(120)
    expect(purchaseEnteredQuantity(24, 6)).toBe(4)
  })

  it('prints the entered Qty while retaining authoritative saved totals', () => {
    const input = purchasePrintInputFromRecord({ purchaseNo: 'STI-AREA', currency: 'USD',
      items: [{ name: 'Banner', quantity: 24, height: 2, width: 3, areaM2: 6, price: 5, total: 120 }] }, 'MJ')
    expect(input.lines[0]!.quantity).toBe(4)
    expect(buildPurchaseDocumentHtml(input)).toContain('120.00 USD')
  })
})

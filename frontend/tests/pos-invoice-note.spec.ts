import { describe, expect, it } from 'vitest'
import { saleEditCartLines } from '../app/utils/pos/return'

describe('POS edit cart — temporary invoice extra text', () => {
  it('recovers the extra text from the stored product-name snapshot', () => {
    const product = { id: 'p1', name: 'Aluminium Frame', quantity: 5, salePrice: 10 }
    const sale = {
      currency: 'USD',
      exchangeRate: 1,
      items: [
        { id: 'i1', productId: 'p1', name: 'Aluminium Frame Red - 2m', unitPrice: 10, quantity: 2 },
        { id: 'i2', productId: 'p1', name: 'Aluminium Frame', unitPrice: 10, quantity: 1 },
      ],
    } as never
    const lines = saleEditCartLines(sale, new Map([['p1', product as never]]))
    // Line with the appended extra text → note input prefilled, name clean.
    expect(lines[0]).toMatchObject({ name: 'Aluminium Frame', note: 'Red - 2m' })
    // Line without extra text → no note, so a re-save appends nothing.
    expect(lines[1].note).toBeUndefined()
    expect(lines[1].name).toBe('Aluminium Frame')
  })
})

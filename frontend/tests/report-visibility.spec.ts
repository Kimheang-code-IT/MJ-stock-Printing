import { describe, expect, it } from 'vitest'
import { isFullyReturnedDocument } from '../app/utils/module/report-visibility'

describe('normal report visibility', () => {
  it('hides fully returned sales and purchases but keeps remaining items visible', () => {
    expect(isFullyReturnedDocument({ items: [{ quantity: '2', returnedQuantity: '2' }] })).toBe(true)
    expect(isFullyReturnedDocument({ items: [{ quantity: 2, returnedQuantity: 1 }] })).toBe(false)
    expect(isFullyReturnedDocument({ items: [{ quantity: 2, returnedQuantity: 2 }, { quantity: 3, returnedQuantity: 0 }] })).toBe(false)
  })
  it('keeps legacy records without return quantities and restores reversed returns', () => {
    expect(isFullyReturnedDocument({})).toBe(false)
    expect(isFullyReturnedDocument({ items: [] })).toBe(false)
    expect(isFullyReturnedDocument({ items: [{ quantity: 1 }] })).toBe(false)
    expect(isFullyReturnedDocument({ items: [{ quantity: 1, returnedQuantity: 0 }] })).toBe(false)
  })
})

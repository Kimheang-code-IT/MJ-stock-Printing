import { describe, expect, it } from 'vitest'
import {
  cartSubtotal,
  createServiceLine,
  lineBaseQuantity,
  lineMaxQuantity,
  productUomOptions,
  uomDisplayQuantity,
  uomDisplayUnitPrice,
} from '../app/utils/pos/cart'

describe('POS cart UOM helpers', () => {
  it('builds the base + alternative UOM options from a product row', () => {
    const options = productUomOptions({
      salePrice: 12,
      baseUomId: 'base-m2',
      baseUomCode: 'M2',
      baseUomSymbol: 'm²',
      uomPrices: [
        { uomId: 'cm2', uomCode: 'CM2', uomSymbol: 'cm²', factorToBase: 0.0001, salePrice: 0.0012 },
      ],
    })
    expect(options.map(o => o.uomId)).toEqual(['base-m2', 'cm2'])
    expect(options[0]).toMatchObject({ factorToBase: 1, salePrice: 12, isBase: true })
    expect(options[1]).toMatchObject({ factorToBase: 0.0001, salePrice: 0.0012 })
  })

  it('returns no options when the product has no base UOM', () => {
    expect(productUomOptions({ salePrice: 5 })).toEqual([])
  })

  it('converts the entered quantity to the base UOM', () => {
    expect(lineBaseQuantity({ quantity: 2, uomFactor: 6 })).toBe(12)
    expect(lineBaseQuantity({ quantity: 3 })).toBe(3)
  })

  it('derives the invoice display quantity/price from a stored base line', () => {
    // Stored base 36 pcs sold as 3 packs of 12: display 3 PK × $24/pkg.
    expect(uomDisplayQuantity(36, 12)).toBe(3)
    expect(uomDisplayUnitPrice(2, 12)).toBe(24)
    // Base-unit lines and missing factors print the stored values as-is.
    expect(uomDisplayQuantity(5)).toBe(5)
    expect(uomDisplayUnitPrice(2.5)).toBe(2.5)
    expect(uomDisplayQuantity(7, 1)).toBe(7)
  })

  it('caps the entered quantity by the remaining base stock', () => {
    expect(lineMaxQuantity({ availableStock: 24, uomFactor: 6 })).toBe(4)
    expect(lineMaxQuantity({ availableStock: 10, uomFactor: 1 })).toBe(10)
  })
})

describe('POS manual service lines', () => {
  it('creates an empty service line: quantity 1, no product and no stock', () => {
    const line = createServiceLine('service-1')
    expect(line).toMatchObject({
      productId: 'service-1',
      name: '',
      imageUrl: null,
      availableStock: 0,
      unitPrice: 0,
      quantity: 1,
      isService: true,
    })
  })

  it('counts the typed amount in the cart subtotal', () => {
    const line = createServiceLine('service-2')
    line.name = 'Printing A4'
    line.unitPrice = 2.5
    expect(cartSubtotal([line])).toBe(2.5)
  })
})

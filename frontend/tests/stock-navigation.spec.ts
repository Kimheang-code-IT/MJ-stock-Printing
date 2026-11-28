import { describe, expect, it } from 'vitest'
import { stockModules } from '../app/config/stock-modules'
import { getModule } from '../app/config/modules'
import { STOCK_OPERATION_META } from '../app/config/pos-options'

/** Stock navigation: only the inventory (products) page; Purchase Stock (Stock In) runs from it. */

describe('stock module routes', () => {
  const products = stockModules.find(module => module.collection === 'products')!

  it('registers the product list at /inventory', () => {
    expect(products.path).toBe('/inventory')
  })

  it('resolves the products module from its detail and create routes', () => {
    expect(getModule('/inventory/prd-1')?.collection).toBe('products')
    expect(getModule('/inventory/new')?.collection).toBe('products')
  })

  it('does not register a separate stock movements page', () => {
    const paths = stockModules.map(module => module.path)
    expect(paths).not.toContain('/stock/movements')
  })

  it('does not register stock in/adjustment/damage/expiry pages', () => {
    const paths = stockModules.map(module => module.path)
    expect(paths).not.toContain('/stock/in')
    expect(paths).not.toContain('/stock/adjustment')
    expect(paths).not.toContain('/stock/damage')
    expect(paths).not.toContain('/stock/expiry')
  })
})

describe('purchase stock (stock in as full-page purchase flow)', () => {
  it('labels the Stock In operation Purchase Stock (no Adjustment on products)', () => {
    expect(STOCK_OPERATION_META.stock_in.label).toBe('Purchase Stock')
    expect(STOCK_OPERATION_META.adjustment.label).toBe('Adjustment')
  })
})

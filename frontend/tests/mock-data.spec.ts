import { describe, expect, it } from 'vitest'
import {
  saleReturns,
  sales,
  stockMovements,
} from './support/mocks/stock-seed'

const APPROVED_MOVEMENT_TYPES = [
  'Stock In',
  'Sale',
  'Sale Return',
  'Purchase Return',
  'Adjustment Increase',
  'Adjustment Decrease',
  'Damage',
]

/**
 * Mock-data completeness contract (seed mirrors the live system): every
 * list/column of the current features renders meaningful, internally
 * consistent rows in mock mode.
 */
describe('mock seed: sale items carry price snapshots', () => {
  it('every sale line has a quantity, price and a consistent total', () => {
    for (const sale of sales) {
      for (const item of (sale.items as Array<Record<string, unknown>>)) {
        expect(Number(item.quantity), `${sale.saleNo}`).toBeGreaterThan(0)
        expect(Number(item.price), `${sale.saleNo}`).toBeGreaterThan(0)
        expect(Number(item.total)).toBeCloseTo(Number(item.price) * Number(item.quantity), 2)
      }
    }
  })
})

describe('mock seed: movement ledger is complete and consistent', () => {
  it('only approved movement types appear', () => {
    const types = new Set(stockMovements.map(row => String(row.type)))
    for (const type of types) expect(APPROVED_MOVEMENT_TYPES, type).toContain(type)
  })

  it('every row has document/product/user display fields', () => {
    for (const row of stockMovements) {
      expect(String(row.documentNo || row.reference || '')).not.toBe('')
      expect(String(row.product ?? '')).not.toBe('')
      expect(String(row.user ?? '')).not.toBe('')
    }
  })

  it('running balances are consistent (balanceAfter = before + qty, qtyIn/out split)', () => {
    for (const row of stockMovements) {
      const qty = Number(row.quantity ?? 0)
      expect(Number(row.balanceAfter)).toBeCloseTo(Number(row.balanceBefore) + qty, 6)
      expect(Number(row.qtyIn ?? 0)).toBe(qty > 0 ? qty : 0)
      expect(Number(row.qtyOut ?? 0)).toBe(qty < 0 ? Math.abs(qty) : 0)
    }
    // Balances never go negative per product.
    const balances = new Map<string, number>()
    for (const row of [...stockMovements].sort((a, b) => String(a.createdAt).localeCompare(String(b.createdAt)))) {
      const pid = String(row.productId)
      balances.set(pid, Number(row.balanceAfter))
    }
    for (const [pid, balance] of balances) {
      expect(balance, pid).toBeGreaterThanOrEqual(0)
    }
  })

  it('returns appear in the ledger', () => {
    expect(stockMovements.some(row => row.type === 'Sale Return')).toBe(
      saleReturns.some(row => Number(row.restockedQuantity) > 0))
    expect(stockMovements.some(row => row.type === 'Purchase Return')).toBe(true)
  })
})

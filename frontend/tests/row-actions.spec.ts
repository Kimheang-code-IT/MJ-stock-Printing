import { describe, expect, it } from 'vitest'
import {
  HARD_DELETE_COLLECTIONS,
  canHardDeleteRecord,
  supportsHardDelete,
} from '../app/utils/module/row-actions'

describe('row action collection rules', () => {
  it('exposes hard delete only for dependency-checked collections', () => {
    for (const collection of ['categories', 'brands', 'products', 'suppliers', 'customers', 'roles', 'documentSequences']) {
      expect(supportsHardDelete(collection), collection).toBe(true)
    }
    for (const collection of ['users', 'sales', 'stockIns', 'customerDebts', 'supplierDebts', 'auditLogs']) {
      expect(supportsHardDelete(collection), collection).toBe(false)
    }
    expect(supportsHardDelete(undefined)).toBe(false)
    expect(supportsHardDelete(null)).toBe(false)
  })

  it('allows hard delete regardless of row status (no activate/deactivate flow)', () => {
    for (const collection of HARD_DELETE_COLLECTIONS) {
      expect(canHardDeleteRecord(collection, 'ACTIVE'), `${collection} active`).toBe(true)
      expect(canHardDeleteRecord(collection, 'INACTIVE'), `${collection} inactive`).toBe(true)
      expect(canHardDeleteRecord(collection), `${collection} no status`).toBe(true)
    }
    expect(canHardDeleteRecord('sales', 'ACTIVE')).toBe(false)
    expect(canHardDeleteRecord(undefined)).toBe(false)
  })
})

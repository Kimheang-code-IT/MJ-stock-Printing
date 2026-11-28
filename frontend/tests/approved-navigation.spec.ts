import { beforeAll, describe, expect, it, vi } from 'vitest'
import { getModule } from '../app/config/modules'
import { stockModules } from '../app/config/stock-modules'
import { ROUTE_PERMISSION } from '../app/utils/role/page-permissions'

/**
 * Approved navigation contract (docs/01): Dashboard, POS, Inventory,
 * Sales Report, Purchase Report, Finance group (Payments / AR / AP /
 * Expenses & Reports / Accounting Periods), Setup, Administration.
 * Purchase entry lives in Inventory; returns live in their owning report.
 */

describe('approved navigation — module contract', () => {
  it('keeps Inventory as the canonical products workspace', () => {
    const products = stockModules.find(module => module.collection === 'products')!
    expect(products.path).toBe('/inventory')
  })

  it('keeps Purchase Report canonical and routes Create to the Inventory purchase form', () => {
    const purchases = stockModules.find(module => module.path === '/reports/purchases')!
    expect(purchases.createPath).toBe('/inventory/purchases/new')
    expect(purchases.createPermission).toBe('stock.in')
  })

  it('has no standalone purchase-creation or return sidebar pages', () => {
    const paths = stockModules.map(module => module.path)
    expect(paths).not.toContain('/inventory/purchases')
    expect(paths).not.toContain('/stock/in')
    // Return collections exist as data contexts, not as page routes with
    // their own sidebar entries (redirects point into the report pages).
    const salesReturns = getModule('/reports/sales-returns')!
    const purchaseReturns = getModule('/reports/purchase-returns')!
    expect(salesReturns.collection).toBe('saleReturns')
    expect(purchaseReturns.collection).toBe('purchaseReturns')
  })

  it('hosts return contexts on the owning report pages', () => {
    const sales = getModule('/reports/sales')!
    const purchases = getModule('/reports/purchases')!
    expect(sales.returnsModulePath).toBe('/reports/sales-returns')
    expect(purchases.returnsModulePath).toBe('/reports/purchase-returns')
    expect(getModule(sales.returnsModulePath!)?.collection).toBe('saleReturns')
    expect(getModule(purchases.returnsModulePath!)?.collection).toBe('purchaseReturns')
  })

  it('labels the finance routes with the approved AR/AP naming', () => {
    const receivables = getModule('/finance/receivables')!
    const payables = getModule('/finance/payables')!
    const payments = getModule('/finance/payments')!
    const periods = getModule('/finance/periods')!
    expect(receivables.title).toBe('Accounts Receivable')
    expect(receivables.collection).toBe('customerDebts')
    expect(payables.title).toBe('Accounts Payable')
    expect(payables.collection).toBe('supplierDebts')
    expect(payments.collection).toBe('payments')
    expect(periods.collection).toBe('accountingPeriods')
  })

  it('gates every approved route with a backend permission', () => {
    const approved = [
      ['/', 'dashboard.view'],
      ['/pos', 'pos.access'],
      ['/inventory', 'stock.view'],
      ['/reports/sales', 'report.sales'],
      ['/reports/purchases', 'report.purchase'],
      ['/finance/payments', 'report.finance'],
      ['/finance/receivables', 'report.customer_debt'],
      ['/finance/payables', 'report.supplier_debt'],
      ['/finance/reports', 'report.finance'],
      ['/finance/periods', 'report.finance'],
      ['/master-data/categories', 'category.view'],
      ['/master-data/brands', 'brand.view'],
      ['/master-data/uoms', 'uom.view'],
      ['/master-data/customers', 'customer.view'],
      ['/master-data/suppliers', 'supplier.view'],
      ['/administration/users', 'user.view'],
      ['/administration/roles', 'role.view'],
      ['/administration/audit-logs', 'audit.view'],
      ['/administration/document-sequences', 'sequence.view'],
      ['/administration/settings', 'settings.view'],
    ] as const
    for (const [path, permission] of approved) {
      expect(ROUTE_PERMISSION[path], `${path} gate`).toBe(permission)
    }
  })
})

describe('legacy route redirects', () => {
  const targets: Array<{ to: string, path: string, query?: Record<string, string> }> = []

  let middleware: (to: { path: string, query: Record<string, string>, hash?: string }) => unknown

  beforeAll(async () => {
    const globalRecords = globalThis as unknown as Record<string, unknown>
    globalRecords.defineNuxtRouteMiddleware = (fn: unknown) => fn
    globalRecords.navigateTo = vi.fn((location: unknown) => location)
    const imported = await import('../app/middleware/legacy-routes.global.ts')
    middleware = (imported.default as unknown) as typeof middleware
  })

  function redirectFor(path: string, query: Record<string, string> = {}) {
    const location = middleware({ path, query, hash: '' }) as { path: string, query: Record<string, string> }
    expect(location).toBeTruthy()
    return location
  }

  it('sends old debt/period/finance reports to the Finance group', () => {
    expect(redirectFor('/reports/customer-debts').path).toBe('/finance/receivables')
    expect(redirectFor('/reports/supplier-debts').path).toBe('/finance/payables')
    expect(redirectFor('/reports/finance').path).toBe('/finance/reports')
    expect(redirectFor('/reports/accounting-periods').path).toBe('/finance/periods')
  })

  it('lands old return reports in their owning report returns context', () => {
    const sales = redirectFor('/reports/sales-returns')
    expect(sales.path).toBe('/reports/sales')
    expect(sales.query.view).toBe('returns')
    const purchases = redirectFor('/reports/purchase-returns')
    expect(purchases.path).toBe('/reports/purchases')
    expect(purchases.query.view).toBe('returns')
  })

  it('moves the purchase form and stock products into Inventory', () => {
    expect(redirectFor('/reports/purchases/new').path).toBe('/inventory/purchases/new')
    expect(redirectFor('/stock/products').path).toBe('/inventory')
    expect(redirectFor('/stock/products/prd-1').path).toBe('/inventory/prd-1')
    expect(redirectFor('/stock/products/new').path).toBe('/inventory/new')
  })

  it('preserves query parameters and keeps unmanaged routes untouched', () => {
    const withQuery = redirectFor('/reports/customer-debts', { customer: 'abc' })
    expect(withQuery.query.customer).toBe('abc')
    expect(middleware({ path: '/pos', query: {}, hash: '' })).toBeUndefined()
    // Setup routes already live at their canonical path — no redirect.
    expect(middleware({ path: '/master-data/customers', query: {}, hash: '' })).toBeUndefined()
    targets.length = 0
  })
})

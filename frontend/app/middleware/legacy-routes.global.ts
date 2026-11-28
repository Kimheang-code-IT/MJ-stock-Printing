/**
 * Legacy route redirects (docs/01 approved navigation):
 * - flat master-data routes → `/setup/*` replacements;
 * - `/stock/*` products workspace → the Inventory page (`/inventory`);
 * - debt/period/finance reports → the FINANCE group (`/finance/*`), with the
 *   approved AR/AP labels;
 * - standalone return reports → their owning report's returns context
 *   (`?view=returns`);
 * - the purchase document form → Inventory (`/inventory/purchases/new`).
 * Remove once old bookmarks and external links have migrated.
 */
const LEGACY_SETUP_PREFIXES = [
  '/categories',
  '/brands',
  '/suppliers',
  '/customers',
] as const

/** Exact-path redirects; query/hash are preserved by the middleware. */
const LEGACY_REDIRECTS: Readonly<Record<string, string>> = {
  '/stock': '/inventory',
  '/stock/products': '/inventory',
  '/reports/customer-debts': '/finance/receivables',
  '/reports/supplier-debts': '/finance/payables',
  '/reports/finance': '/finance/reports',
  '/reports/accounting-periods': '/finance/periods',
  '/reports/sales-returns': '/reports/sales?view=returns',
  '/reports/purchase-returns': '/reports/purchases?view=returns',
  '/reports/purchases/new': '/inventory/purchases/new',
  // Accounting ledger features removed (business decision 2026-11):
  // journal entries, GL, TB, BS, CF, P&L, opening balances. Deep links keep
  // working by landing on Expenses & Reports.
  '/finance/journal-entries': '/finance/reports',
  '/finance/general-ledger': '/finance/reports',
  '/finance/trial-balance': '/finance/reports',
  '/finance/profit-loss': '/finance/reports',
  '/finance/balance-sheet': '/finance/reports',
  '/finance/cash-flow': '/finance/reports',
  '/finance/opening-balances': '/finance/reports',
}

export default defineNuxtRouteMiddleware((to) => {
  const path = to.path.replace(/\/+$/, '') || '/'
  const isLegacySetup = LEGACY_SETUP_PREFIXES.some(
    prefix => path === prefix || path.startsWith(`${prefix}/`),
  )
  if (isLegacySetup) {
    return navigateTo(
      { path: `/master-data${path}`, query: to.query, hash: to.hash },
      { replace: true },
    )
  }
  // The former "Setup" group is now "Master Data" (approved navigation);
  // deep links to /setup/* keep working through this redirect.
  if (path === '/setup' || path.startsWith('/setup/')) {
    return navigateTo(
      { path: `/master-data${path.slice('/setup'.length)}`, query: to.query, hash: to.hash },
      { replace: true },
    )
  }
  const target = LEGACY_REDIRECTS[path]
  if (target) {
    const [redirectPath, redirectQuery = ''] = target.split('?')
    const query = redirectQuery
      ? { ...to.query, ...Object.fromEntries(new URLSearchParams(redirectQuery)) }
      : to.query
    return navigateTo(
      { path: redirectPath, query, hash: to.hash },
      { replace: true },
    )
  }
  // Product document subpaths move with the Inventory page.
  if (path.startsWith('/stock/products/')) {
    return navigateTo(
      { path: `/inventory/${path.slice('/stock/products/'.length)}`, query: to.query, hash: to.hash },
      { replace: true },
    )
  }
  return
})

/** Shared Stock & POS option lists. */
export const PAYMENT_METHODS = ['Cash', 'Bank'] as const
/** Keep the existing API/storage vocabulary while showing two clear choices. */
export const PAYMENT_METHOD_FILTER_OPTIONS = [
  { label: 'Cash', value: 'CASH' },
  { label: 'Bank', value: 'BANK_QR' },
] as const

export const STOCK_OPERATION_TYPES = ['stock_in', 'adjustment', 'damage'] as const

export type StockOperationType = (typeof STOCK_OPERATION_TYPES)[number]

/** Movement-kind filter used by the stock history dialog on the Stock list
 *  (Current Stock is display-only and never opens the dialog). */
export type StockHistoryKind = 'stock_in' | 'stock_out' | 'damage'

export const STOCK_OPERATION_META: Record<StockOperationType, { label: string, icon: string, color: 'success' | 'primary' | 'warning' | 'error' }> = {
  // Stock In is labelled Purchase Stock — the full-page purchase flow is the
  // only stock-in surface (no Adjustment action on products).
  stock_in: { label: 'Purchase Stock', icon: 'i-lucide-package-plus', color: 'success' },
  adjustment: { label: 'Adjustment', icon: 'i-lucide-scale', color: 'primary' },
  damage: { label: 'Damage', icon: 'i-lucide-package-x', color: 'warning' },
}

/** Backend permission required by each product row stock action. */
export const STOCK_OPERATION_PERMISSIONS: Record<StockOperationType, string> = {
  stock_in: 'stock.in',
  adjustment: 'stock.adjust',
  damage: 'stock.damage',
}

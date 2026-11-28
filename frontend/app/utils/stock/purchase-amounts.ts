import { multiplyDecimalSafe } from './numbers'

type DimensionalLine = { quantity?: unknown, height?: unknown, width?: unknown, areaM2?: unknown }

/** Saved area snapshots win until a dimension input explicitly recalculates it. */
export function purchaseAreaM2(line: DimensionalLine): number | null {
  const saved = Number(line.areaM2 || 0)
  if (saved > 0) return saved
  const height = Number(line.height || 0)
  const width = Number(line.width || 0)
  return height > 0 && width > 0 ? multiplyDecimalSafe(height, width, 4) : null
}

/** Canonical stock/billing quantity = per-piece area × manual Qty. */
export function purchaseBilledQuantity(line: DimensionalLine): number {
  const area = purchaseAreaM2(line)
  return multiplyDecimalSafe(Number(line.quantity || 0), area == null ? 1 : area, 4)
}

/** Stored documents keep billed stock quantity; forms show the entered Qty. */
export function purchaseEnteredQuantity(quantity: unknown, area: unknown): number {
  const base = Number(quantity || 0)
  const size = Number(area || 0)
  return multiplyDecimalSafe(size > 0 ? base / size : base, 1, 4)
}

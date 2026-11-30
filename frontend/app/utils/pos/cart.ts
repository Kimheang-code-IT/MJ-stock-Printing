import { multiplyDecimalSafe, roundQty } from '~/utils/stock/numbers'

/** One selectable sale UOM for a POS line (base + product alternatives). */
export type PosLineUom = {
  uomId: string
  code: string
  symbol?: string
  /** Base quantity = entered quantity × factorToBase. */
  factorToBase: number
  /** Price for ONE unit of this UOM (in the product's own currency). */
  salePrice: number
  isBase?: boolean
  isDefault?: boolean
}

/** Monotonic unique key for one cart line — the SAME product may sit on
 *  several lines (each with its own qty and invoice extra text). */
let lineSequence = 0
export function nextLineKey(): string {
  lineSequence += 1
  return `L${Date.now().toString(36)}-${lineSequence}`
}

export type PosCartLine = {
  /** Unique cart-line key (v-for and line handlers); NOT a product id. */
  key: string
  productId: string
  name: string
  imageUrl: string | null
  /** Remaining stock (raw quantity). */
  availableStock: number
  unitPrice: number
  quantity: number
  /** Manual SERVICE line: description + amount only, no product/stock. */
  isService?: boolean
  /** Local checkout-only marker; persisted through the normal service line contract. */
  isAdditionalCharge?: boolean
  /** Sold-by-area dimensions in metres (optional, set together). */
  height?: number
  width?: number
  /** Derived area in m² per piece (height × width) when the dimensions are set. */
  areaM2?: number
  /** Manual piece count for NEW sold-by-area lines: billed m² = areaM2 ×
   *  pieces. Absent on return/edit lines, where quantity is already the
   *  billed m² total. */
  pieces?: number
  /** POS return mode: the original sale-item id this line returns. */
  saleItemId?: string
  /** Selected sale UOM (defaults to the product's base UOM). */
  uomId?: string
  uomCode?: string
  uomSymbol?: string
  /** Conversion factor to the product's base UOM (base qty = qty × factor). */
  uomFactor?: number
  /** Every selectable UOM for this product (base + alternatives). */
  availableUoms?: PosLineUom[]
  /** TEMPORARY extra text for THIS invoice only: appended to the product name
   *  on the sale item snapshot; the real product name is never updated. */
  note?: string
}

/**
 * A fresh manual SERVICE cart line: free-text description + amount, quantity
 * fixed at 1 (no product, no stock, no UOM). `id` is a synthetic cart key.
 */
export function createServiceLine(id: string): PosCartLine {
  return {
    key: nextLineKey(),
    productId: id,
    name: '',
    imageUrl: null,
    availableStock: 0,
    unitPrice: 0,
    quantity: 1,
    isService: true,
  }
}

/** One optional invoice charge, included in the normal totals and service payload. */
export function withAdditionalCharge(lines: PosCartLine[], value: unknown, label: string): PosCartLine[] {
  const parsed = Number(value || 0)
  const amount = Number.isFinite(parsed) ? roundMoney(Math.max(0, parsed)) : 0
  const existing = lines.find(line => line.isAdditionalCharge)
  const otherLines = lines.filter(line => !line.isAdditionalCharge)
  if (!amount) return otherLines
  return [...otherLines, {
    ...createServiceLine(existing?.productId || 'checkout-additional-charge'),
    name: label,
    unitPrice: amount,
    isAdditionalCharge: true,
  }]
}

/** Area in m² of a line, or null for a plain count line. */
export function lineAreaM2(line: Pick<PosCartLine, 'height' | 'width'>): number | null {
  const height = Number(line.height || 0)
  const width = Number(line.width || 0)
  if (height > 0 && width > 0) return multiplyDecimalSafe(height, width, 4)
  return null
}

/**
 * Per-piece area of a line in m²: the stored snapshot when present, else
 * height × width. Null for a plain count line.
 */
export function linePerPieceAreaM2(line: Pick<PosCartLine, 'height' | 'width' | 'areaM2'>): number | null {
  const stored = Number(line.areaM2 || 0)
  if (stored > 0) return stored
  return lineAreaM2(line)
}

/**
 * Piece count (QTY) of a line: the manual piece count when present; stored
 * lines (return/edit/reprint) divide the saved billed m² by the per-piece
 * area so the display shows pieces again. Plain count lines use the quantity.
 */
export function linePieceCount(line: PosCartLine): number {
  const area = linePerPieceAreaM2(line)
  if (area == null || !(area > 0)) return Number(line.quantity || 0)
  if (line.pieces != null) return Number(line.pieces || 0)
  return roundQty(Number(line.quantity || 0) / area)
}

/**
 * Total billed m² of a line = height × width × pieces (QTY), or null for a
 * plain count line. Stored lines keep the saved billed total unchanged.
 */
export function lineTotalAreaM2(line: PosCartLine): number | null {
  if (linePerPieceAreaM2(line) == null) return null
  return lineBilledQuantity(line)
}

/** Dimension edits must never overwrite the user's Qty, even mid-entry. */
export function setLineDimensions(line: PosCartLine, height?: number, width?: number): void {
  const previousArea = line.areaM2 ?? lineAreaM2(line)
  const pieces = line.pieces ?? (previousArea != null && previousArea > 0
    ? multiplyDecimalSafe(Number(line.quantity || 0) / previousArea, 1, 4)
    : Number(line.quantity || 1))
  line.height = height
  line.width = width
  line.areaM2 = lineAreaM2(line) ?? undefined
  line.pieces = pieces > 0 ? pieces : 1
  line.quantity = line.pieces
}

/** Quantity in the product's base UOM (what stock and the backend use). */
export function lineBaseQuantity(line: Pick<PosCartLine, 'quantity' | 'uomFactor'>): number {
  const factor = Number(line.uomFactor || 1)
  return roundQty(Number(line.quantity || 0) * (factor > 0 ? factor : 1))
}

/**
 * Billed m² of a sold-by-area line: per-piece area × manual piece count.
 * Lines without a piece count (return/edit mode) already store the billed
 * total in `quantity`; plain count lines bill their quantity unchanged.
 */
export function lineBilledQuantity(line: PosCartLine): number {
  const area = linePerPieceAreaM2(line)
  if (area == null || line.pieces == null) return Number(line.quantity || 0)
  return multiplyDecimalSafe(area, Number(line.pieces || 0), 4)
}

/** Highest piece count allowed by the line's remaining base stock (area lines). */
export function lineMaxPieces(line: PosCartLine): number {
  const area = lineAreaM2(line)
  if (area == null || !(area > 0)) return lineMaxQuantity(line)
  return Math.max(0, Math.floor((Number(line.availableStock || 0) + 1e-9) / area))
}

/** Highest entered quantity allowed by the line's remaining base stock. */
export function lineMaxQuantity(line: Pick<PosCartLine, 'availableStock' | 'uomFactor'>): number {
  const factor = Number(line.uomFactor || 1)
  const stock = Number(line.availableStock || 0)
  if (!(factor > 0)) return stock
  return Math.max(0, Math.floor((stock + 1e-9) / factor))
}

/**
 * Stored lines keep quantities in the product's BASE unit; the invoice shows
 * the SELECTED sale unit: entered = base ÷ factor (plain base when no factor).
 */
export function uomDisplayQuantity(baseQuantity: number, uomFactor?: number): number {
  const factor = Number(uomFactor || 1)
  if (!(factor > 0) || factor === 1) return roundQty(baseQuantity)
  return roundQty(baseQuantity / factor)
}

/** Per-SELECTED-unit display price for a stored per-base price (base × factor). */
export function uomDisplayUnitPrice(perBasePrice: number, uomFactor?: number): number {
  const factor = Number(uomFactor || 1)
  return roundMoney(perBasePrice * (factor > 0 ? factor : 1))
}

/**
 * Build the selectable sale UOMs of a product master row. The base UOM is
 * always present (factor 1, product sale price); each alternative UOM carries
 * its own conversion factor and price. Returns an empty list when the product
 * has no base UOM configured (UOM switching stays unavailable).
 */
export function productUomOptions(row: Record<string, unknown>): PosLineUom[] {
  const basePrice = Number(row.salePrice ?? row.selling_price ?? 0)
  const options: PosLineUom[] = []
  const baseUomId = String(row.baseUomId ?? '').trim()
  if (baseUomId) {
    options.push({
      uomId: baseUomId,
      code: String(row.baseUomCode ?? '').trim() || '—',
      symbol: row.baseUomSymbol ? String(row.baseUomSymbol) : undefined,
      factorToBase: 1,
      salePrice: basePrice,
      isBase: true,
    })
  }
  const prices = (row.uomPrices ?? row.uom_prices ?? []) as Record<string, unknown>[]
  for (const price of Array.isArray(prices) ? prices : []) {
    const uomId = String(price.uomId ?? '').trim()
    if (!uomId || uomId === baseUomId) continue
    const factor = Number(price.factorToBase ?? 1) || 1
    // Conversion-only rows (price not set / zero) derive the per-unit price
    // from the base price × factor (base units per convert unit).
    const storedPrice = Number(price.salePrice ?? 0)
    const salePrice = storedPrice > 0 ? storedPrice : basePrice * factor
    options.push({
      uomId,
      code: String(price.uomCode ?? '').trim() || '—',
      symbol: price.uomSymbol ? String(price.uomSymbol) : undefined,
      factorToBase: factor,
      salePrice,
      isDefault: price.isDefaultSale === true || price.isDefaultSale === 'true',
    })
  }
  return options
}

export function lineGross(line: PosCartLine): number {
  return roundMoney(line.unitPrice * lineBilledQuantity(line))
}

export function lineNet(line: PosCartLine): number {
  return roundMoney(lineGross(line))
}

export function cartSubtotal(lines: PosCartLine[]): number {
  return roundMoney(lines.reduce((sum, line) => sum + lineGross(line), 0))
}

export function cartTotal(lines: PosCartLine[]): number {
  return roundMoney(lines.reduce((sum, line) => sum + lineNet(line), 0))
}

export function roundMoney(value: number): number {
  return Math.round((Number(value) || 0) * 100) / 100
}

export function productImageUrl(row: Record<string, unknown>): string | null {
  const candidates = [row.imageUrl, row.image, row.photoUrl, row.thumbnailUrl]
  for (const value of candidates) {
    const text = String(value || '').trim()
    if (text) return text
  }
  return null
}

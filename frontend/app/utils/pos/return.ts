import type { AppRecord } from '~/config/admin-seed'
import type { SaleDetail } from '~/repositories/contracts/entities'
import { roundQty } from '~/utils/stock/numbers'
import {
  nextLineKey,
  productImageUrl,
  productUomOptions,
  roundMoney,
  uomDisplayQuantity,
  uomDisplayUnitPrice,
  type PosCartLine,
} from '~/utils/pos/cart'

/**
 * Build the POS edit-mode cart from an original sale: every sold line with its
 * original price and full quantity so the invoice can be edited
 * (lines/prices/quantities) and re-saved via PATCH.
 */
export function saleEditCartLines(
  sale: SaleDetail,
  productById: Map<string, AppRecord>,
): PosCartLine[] {
  return sale.items.map((item) => {
    // Manual SERVICE line: no product, keep the description editable.
    if (item.productId == null) {
      return {
        key: nextLineKey(),
        productId: `service-${item.id}`,
        name: item.name,
        imageUrl: null,
        availableStock: 0,
        unitPrice: roundMoney(item.unitPrice),
        quantity: Number(item.quantity || 0),
        saleItemId: item.id,
        isService: true,
      }
    }
    const product = productById.get(item.productId) || null
    const baseQuantity = Number(item.quantity || 0)
    // Match the stored UOM snapshot against the product's UOM options so the
    // edit cart shows the same unit the invoice was sold in.
    const options = product ? productUomOptions(product as unknown as Record<string, unknown>) : []
    const selected = options.find(uom => uom.code === String(item.uomCode || '')) || null
    const factor = selected?.factorToBase ?? item.uomFactor
    // Sold-by-area lines: stored quantity is the billed m² (per-piece area ×
    // pieces). Derive the piece count so the cart shows editable pieces and
    // the billed total recomputes as area × pieces.
    const area = Number(item.areaM2 || 0) > 0 ? Number(item.areaM2) : null
    const pieces = area != null ? Math.max(1, roundQty(baseQuantity / area)) : undefined
    // Recover the TEMPORARY invoice extra text: the stored snapshot name is
    // `product name + extra text`; show the extra part in the note input so
    // re-saving the edit appends it exactly once.
    const productName = product ? String(product.name || '') : ''
    const note = productName && String(item.name || '').startsWith(productName)
      ? String(item.name).slice(productName.length).trim()
      : ''
    return {
      key: nextLineKey(),
      productId: item.productId,
      name: productName || String(item.name || ''),
      imageUrl: product ? productImageUrl(product) : null,
      // The edit reverses the original line back into stock first, so at least
      // the originally sold quantity is always available to keep.
      availableStock: Number(product?.quantity || 0) + baseQuantity,
      // Cart quantities/prices are in the SELECTED unit: entered = base ÷
      // factor, per-unit price = per-base × factor (totals unchanged).
      unitPrice: uomDisplayUnitPrice(Number(item.unitPrice || 0), factor),
      height: item.height,
      width: item.width,
      areaM2: item.areaM2,
      pieces,
      quantity: pieces ?? uomDisplayQuantity(baseQuantity, factor),
      saleItemId: item.id,
      uomId: selected?.uomId,
      uomCode: selected?.code ?? item.uomCode,
      uomSymbol: selected?.symbol,
      uomFactor: factor,
      availableUoms: options,
      ...(note ? { note } : {}),
    }
  })
}

/**
 * Build the POS return-mode cart from an original sale: only the lines that
 * still have a returnable quantity, carrying the original price and
 * currency so Submit records a faithful Sale Return.
 */
export function saleReturnCartLines(
  sale: SaleDetail,
  productById: Map<string, AppRecord>,
): PosCartLine[] {
  const lines: PosCartLine[] = []
  for (const item of sale.items) {
    const returnable = roundMoney(Math.max(0, Number(item.quantity || 0) - Number(item.returnedQuantity || 0)))
    if (returnable <= 0) continue
    // Manual SERVICE line: no product, description carried in `name`.
    if (item.productId == null) {
      lines.push({
        key: nextLineKey(),
        productId: `service-${item.id}`,
        name: item.name,
        imageUrl: null,
        availableStock: returnable,
        unitPrice: roundMoney(item.unitPrice),
        quantity: returnable,
        saleItemId: item.id,
        isService: true,
      })
      continue
    }
    const product = productById.get(item.productId) || null
    lines.push({
      key: nextLineKey(),
      productId: item.productId,
      name: item.name,
      imageUrl: product ? productImageUrl(product) : null,
      availableStock: returnable,
      unitPrice: roundMoney(item.unitPrice),
      height: item.height,
      width: item.width,
      areaM2: item.areaM2,
      quantity: returnable,
      saleItemId: item.id,
    })
  }
  return lines
}

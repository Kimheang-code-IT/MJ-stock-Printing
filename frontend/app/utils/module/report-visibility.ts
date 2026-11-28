/** Normal report lists omit fully returned documents; source records remain available. */
export function isFullyReturnedDocument(row: Record<string, unknown>): boolean {
  const items = Array.isArray(row.items) ? row.items as Record<string, unknown>[] : []
  return items.length > 0 && items.every(item =>
    Number(item.quantity) > 0 && Number(item.returnedQuantity ?? 0) >= Number(item.quantity),
  )
}

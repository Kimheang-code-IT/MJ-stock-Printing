/**
 * Shared rules for list/detail row actions.
 *
 * Keeps the action menus in `WorkspaceView` and `DocumentView` consistent:
 * which collections can be hard-deleted. There is no activate/deactivate
 * row action (removed 2026-11 by business decision) — rows are deleted
 * directly and the backend's dependency-checked DELETE endpoint refuses
 * records that are still referenced (409 with a business explanation).
 */

/** Collections whose backend exposes a dependency-checked DELETE endpoint. */
export const HARD_DELETE_COLLECTIONS = new Set<string>([
  'categories',
  'brands',
  'uoms',
  'products',
  'suppliers',
  'customers',
  'roles',
  'documentSequences',
])

export function supportsHardDelete(collection?: string | null): boolean {
  return Boolean(collection && HARD_DELETE_COLLECTIONS.has(collection))
}

/**
 * Hard delete is allowed for every deletable collection regardless of row
 * status; the backend decides whether references block the delete.
 */
export function canHardDeleteRecord(
  collection: string | null | undefined,
  _status?: unknown,
): boolean {
  return supportsHardDelete(collection)
}

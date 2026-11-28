import AppExchangeRateDialog from '~/components/common/AppExchangeRateDialog.vue'

/** Legacy USD rate=1 is an identity placeholder, not a USD→KHR quote. */
export function useInvoiceExchangeRate() {
  const dialog = useOverlay().create(AppExchangeRateDialog)
  return async (savedRate?: number): Promise<number | undefined> => {
    if (Number.isFinite(savedRate) && Number(savedRate) > 1) return Number(savedRate)
    const result = await dialog.open({ minRate: 2 }).result
    return typeof result === 'number' && Number.isFinite(result) && result > 1 ? result : undefined
  }
}

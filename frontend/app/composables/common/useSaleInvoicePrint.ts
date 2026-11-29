import type { PrintPaperSize } from '~/utils/print/html'
import {
  printSaleInvoice,
  saleReceiptPrintInput,
  type SaleInvoicePrintInput,
} from '~/utils/print/invoice'
import { usePosCommands, useSettingsRepositories } from '~/repositories/index'
import { apiErrorMessage, isApiErrorHandled } from '~/utils/api/errors'
import { useInvoiceExchangeRate } from '~/composables/common/useInvoiceExchangeRate'

/**
 * Shared "print sale invoice" for list screens (Sales Report, customer
 * history) and the AR debt-payment flow: load the stored receipt snapshot and
 * hand it straight to the browser print dialog on A4 (the only paper size) —
 * no chooser, no preview. The document always renders in the sale's OWN
 * currency/rate via the ONE shared invoice template.
 */
export function useSaleInvoicePrint() {
  const posCommands = usePosCommands()
  const { appInfo } = useSettingsRepositories()
  const { t } = useI18n()
  const toast = useToast()
  const invoiceExchangeRate = useInvoiceExchangeRate()

  /** True while the receipt is fetched / printed — blocks duplicate prints. */
  const busy = ref(false)

  /** Receipt snapshot + shop branding → the shared invoice print input. */
  async function buildReceiptInput(targetSaleId: string): Promise<SaleInvoicePrintInput> {
    const [receipt, info] = await Promise.all([
      posCommands.getSaleReceipt(targetSaleId),
      appInfo.get().catch(() => null),
    ])
    const shopName = String(info?.businessName || info?.applicationName || '').trim() || 'MJ Printing'
    const input: SaleInvoicePrintInput = saleReceiptPrintInput(receipt, shopName)
    if (info) {
      input.logoUrl = String(info.branding?.mainLogoUrl || '').trim() || undefined
      input.businessName = shopName
      input.businessDescription = String(info.description || '').trim() || undefined
      input.businessAddress = String(info.address || '').trim() || undefined
      input.businessPhone = String(info.supportPhone || '').trim() || undefined
      // Flexible invoice style (logo scale, row heights) from Settings.
      if (info.printStyle) input.style = info.printStyle
    }
    return input
  }

  /** Print one sale's invoice directly by id (A4, browser print dialog). */
  async function printSaleById(targetSaleId: string, size: PrintPaperSize = 'A4') {
    const value = String(targetSaleId ?? '').trim()
    if (!value || busy.value) return
    busy.value = true
    try {
      const input = await buildReceiptInput(value)
      if (input.currency === 'USD') {
        const rate = await invoiceExchangeRate(input.exchangeRate)
        if (!rate) return
        input.exchangeRate = rate
      }
      await printSaleInvoice(input, size)
    }
    catch (error: unknown) {
      if (!isApiErrorHandled(error)) {
        toast.add({
          title: t('app.pos.printInvoiceFailed'),
          description: apiErrorMessage(error, t('app.pos.printInvoiceFailed')),
          color: 'error',
        })
      }
    }
    finally {
      busy.value = false
    }
  }

  return {
    busy,
    printSaleById,
  }
}

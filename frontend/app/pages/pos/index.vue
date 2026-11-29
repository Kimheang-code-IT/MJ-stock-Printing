<script setup lang="ts">
import PosCartPanel from '~/components/pos/PosCartPanel.vue'
import PosCheckoutPanel from '~/components/pos/PosCheckoutPanel.vue'
import PosProductBrowser from '~/components/pos/PosProductBrowser.vue'
import { useAppHeader } from '~/composables/layout/useAppHeader'
import { useCurrencyRateDialog } from '~/composables/common/useCurrencyRateDialog'
import { useInvoiceExchangeRate } from '~/composables/common/useInvoiceExchangeRate'
import { usePosChrome } from '~/composables/layout/usePosChrome'
import { usePageSeo } from '~/composables/usePageSeo'
import { usePosCommands, useSettingsRepositories } from '~/repositories/index'
import type { PosCartLine } from '~/utils/pos/cart'
import type { PrintStyleOverride } from '~/utils/print/html'
import {
  cartSubtotal,
  createServiceLine,
  lineAreaM2,
  lineBaseQuantity,
  nextLineKey,
  productImageUrl,
  productUomOptions,
  roundMoney,
  setLineDimensions,
  uomDisplayQuantity,
  uomDisplayUnitPrice,
  withAdditionalCharge,
} from '~/utils/pos/cart'
import {
  checkoutDepositTotal,
  checkoutDue,
  checkoutOutstanding,
  checkoutPaidNow,
  checkoutSaleNet,
  type CheckoutDebtRow,
} from '~/utils/pos/checkout'
import { printSaleInvoice, saleReceiptPrintInput, type SaleInvoicePrintInput } from '~/utils/print/invoice'
import { apiErrorMessage, isApiErrorHandled } from '~/utils/api/errors'
import { saleEditCartLines, saleReturnCartLines } from '~/utils/pos/return'

definePageMeta({ titleKey: 'app.nav.pos', permission: 'pos.access' })

/**
 * POS workspace: product card grid + cart, then checkout (customer/summary/payment).
 * Submit auto-prints the bilingual invoice (no invoice dialog).
 */
type PosStep = 'cart' | 'checkout'

const store = useAppDataStore()
const route = useRoute()
const preferences = usePreferencesStore()
const auth = useAuthStore()
const { t, locale } = useI18n()
const { clear } = useAppHeader()
const { hidePosAppHeader, leavePos } = usePosChrome()
const posCommands = usePosCommands()
const { appInfo } = useSettingsRepositories()
const toast = useToast()
const invoiceExchangeRate = useInvoiceExchangeRate()

const shopName = ref('MJ Printing')
/** Letterhead details from System Settings → App Info (used on printed invoices). */
const shopAddress = ref('')
const shopDescription = ref('')
const shopPhone = ref('')
const shopLogoUrl = ref('/logo.png')
/** Flexible invoice print style (Administration → invoice settings). */
const invoiceStyle = ref<PrintStyleOverride | undefined>(undefined)
const step = ref<PosStep>('cart')
const search = ref('')
const categoryId = ref('')
const cart = ref<PosCartLine[]>([])
const additionalCharge = computed(() => cart.value.find(line => line.isAdditionalCharge)?.unitPrice || 0)
function updateAdditionalCharge(value: number | undefined) {
  if (viewMode.value || returnMode.value || editMode.value) return
  cart.value = withAdditionalCharge(cart.value, value, t('app.pos.additionalChargeLine'))
}
const customerId = ref<string | undefined>(undefined)
const customerName = ref('')
/** Read-only customer snapshot (phone/location live on the customer record;
 *  the checkout panel shows the Name selector only). */
const customerPhone = ref('')
const customerLocation = ref('')
const paymentMethod = ref<string>('Cash')
const paidInput = ref<number | undefined>()
const includedDebtIds = ref<string[]>([])
const depositInput = ref(0)
const completing = ref(false)
// ONE document currency for the whole sale (cart → checkout → invoice):
// cart line unitPrice is stored in the sale currency; switching the global
// cart currency converts the stored prices exactly once at the entered rate.
const saleCurrency = ref<'USD' | 'KHR'>('USD')
const exchangeRateInput = ref<number | undefined>()
const saleRate = computed(() =>
  Math.max(0, Number(exchangeRateInput.value || (saleCurrency.value === 'USD' ? 1 : 0))))
/** Convert every stored cart price between currencies — once per switch, so
 *  toggling repeatedly never double-converts an amount. */
function convertCartLines(from: 'USD' | 'KHR', to: 'USD' | 'KHR', rate: number) {
  if (from === to || !(Number(rate) > 0)) return
  const factor = to === 'KHR' ? rate : 1 / rate
  cart.value.forEach((line) => {
    line.unitPrice = roundMoney(line.unitPrice * factor)
  })
}
/** Shared toggle logic: switching to KHR asks for the exchange rate through
 *  the shared dialog; cancelling keeps the previous currency. Switching
 *  currency also invalidates debt settling (debts keep their own currency). */
const {
  dialogOpen: exchangeRateDialogOpen,
  toggle: onSaleCurrencyChange,
  confirm: applySaleExchangeRate,
} = useCurrencyRateDialog({
  currency: saleCurrency,
  rate: exchangeRateInput,
  onChanged: () => {
    includedDebtIds.value = []
    depositInput.value = 0
  },
})

/** Global cart currency switch (cart header selector): runs the shared
 *  rate-dialog flow, then converts the stored cart prices once. */
function onSaleCurrencyRequested(value: 'USD' | 'KHR') {
  if (returnMode.value) return
  if (value === saleCurrency.value) return
  const from = saleCurrency.value
  if (value === 'KHR' && saleRate.value <= 1) {
    // No rate yet — the shared dialog collects it; convert on confirm.
    onSaleCurrencyChange('KHR')
    return
  }
  const rate = saleRate.value
  onSaleCurrencyChange(value)
  exchangeRateInput.value = rate > 1 ? rate : undefined
  convertCartLines(from, value, rate)
}

/** Shared rate dialog confirmed: record the rate, switch to KHR, convert. */
function onConfirmSaleRate(rate: number) {
  const parsed = Number(rate)
  if (!Number.isFinite(parsed) || parsed <= 0) return
  applySaleExchangeRate(parsed)
  convertCartLines('USD', 'KHR', parsed)
}
const lastSaleNo = ref('')
const lastSaleId = ref('')

/* ------------------------------ return mode ------------------------------ */
/** POS return mode: the original invoice is loaded and Submit records an
 *  immutable Sale Return against it (never a new sale). */
const returnMode = ref(false)
const returnSaleId = ref('')
const returnInvoiceNo = ref('')
const returnReason = ref('')
const returnRestock = ref(true)
const returnLoading = ref(false)

/* ------------------------------- edit mode ------------------------------- */
/** POS edit mode: an existing invoice is loaded with its original lines and
 *  prices; Submit re-saves it via PATCH (reverse + reapply on the backend). */
const editMode = ref(false)
const editSaleId = ref('')
const editInvoiceNo = ref('')
const editLoading = ref(false)
const editNote = ref('')

/** View-only: Sales Report Sale No → checkout panel, no edits / no submit. */
const viewMode = ref(false)
const viewSaleId = ref('')
const viewInvoiceNo = ref('')

/** Canonical backend tender method → the POS checkout label. */
const SALE_METHOD_TO_UI: Record<string, string> = {
  CASH: 'Cash',
  BANK_QR: 'Bank',
  CUSTOMER_DEBT: 'Credit',
}

onBeforeUnmount(() => {
  hidePosAppHeader.value = false
  clear()
})
usePageSeo({ title: () => t('app.pages.pos') })

// POS is a focused workspace: hide the app header on every step (the cart and
// checkout panels own their own Back / Next buttons).
hidePosAppHeader.value = true

onMounted(async () => {
  void store.fetchList('products')
  void store.fetchList('customers')
  void store.fetchList('categories')
  try {
    const info = await appInfo.get()
    const name = String(info.businessName || info.applicationName || '').trim()
    if (name) shopName.value = name
    shopAddress.value = String(info.address || '').trim()
    shopDescription.value = String(info.description || '').trim()
    shopPhone.value = String(info.supportPhone || '').trim()
    shopLogoUrl.value = String(info.branding?.mainLogoUrl || '').trim() || '/logo.png'
    // Flexible invoice print style (logo scale, row heights) from Settings.
    invoiceStyle.value = info.printStyle || undefined
  }
  catch {
    // Keep default shop name when settings are unavailable.
  }
  const returnId = String(route.query.returnSaleId || '')
  if (returnId) {
    await loadReturnSale(returnId)
    return
  }
  const viewId = String(route.query.viewSaleId || '')
  if (viewId) {
    await loadViewSale(viewId)
    return
  }
  // Canonical deep-link (docs/03): /pos?invoice=<id>&mode=edit — same as
  // the ?editSaleId= shorthand used by Sales Report actions.
  const canonicalEditId = String(route.query.invoice || '')
  const canonicalEditMode = String(route.query.mode || '') === 'edit'
  const editId = String(route.query.editSaleId || '')
  if (canonicalEditId && canonicalEditMode) {
    await loadEditSale(canonicalEditId)
    return
  }
  if (editId) await loadEditSale(editId)
})

const canOperate = computed(() =>
  auth.canAccessPage('pos.access'))

const currency = computed(() => preferences.currency)

const categoryOptions = computed(() => [
  { label: t('app.pos.allCategories'), value: '' },
  ...store.list('categories')
    .filter(row => String(row.status || 'Active') !== 'Inactive')
    .map(row => ({ label: String(row.name || ''), value: String(row.id) })),
])

const products = computed(() => {
  const q = search.value.trim().toLowerCase()
  return store.list('products')
    .filter(row => String(row.status || 'Active') !== 'Inactive')
    .filter(row => !categoryId.value || String(row.categoryId) === categoryId.value)
    .filter((row) => {
      if (!q) return true
      return [row.name, row.code]
        .map(value => String(value || '').toLowerCase())
        .some(value => value.includes(q))
    })
})

/** Checkout customer options: label = name (displayed), phone/location ride
 *  on the item so the selector can search and show them (name · phone ·
 *  address) for faster selection. */
const customerOptions = computed(() =>
  store.list('customers')
    // Current CustomerOut has no status field; retain older inactive filtering.
    .filter(row => String(row.status || 'Active').toUpperCase() === 'ACTIVE')
    .map(row => ({
      label: String(row.name || ''),
      value: String(row.id),
      phone: String(row.phone || ''),
      location: String(row.location || row.address || ''),
      /** Marks the seeded system walk-in record (default checkout customer). */
      isWalkIn: row.is_walk_in === true || row.isWalkIn === true,
      description: [row.phone, row.location || row.address]
        .map(part => String(part || '').trim())
        .filter(Boolean)
        .join(' · '),
    })),
)

/** True when the selected checkout customer is the system walk-in record.
 *  Walk-in sales cannot take debt (spec §5.11). */
const isWalkInSelected = computed(() => {
  if (!customerId.value) return false
  const row = store.get('customers', String(customerId.value))
  return row?.is_walk_in === true || row?.isWalkIn === true
})

/** Default the checkout customer to the seeded walk-in record so an anonymous
 *  cash sale shows it selected (the backend already falls back to walk-in). */
function applyDefaultCustomer() {
  if (customerId.value) return
  const walkIn = customerOptions.value.find(option => option.isWalkIn)
  if (!walkIn) return
  customerId.value = walkIn.value
  customerName.value = walkIn.label
}

const openDebts = computed<CheckoutDebtRow[]>(() => {
  if (!customerId.value) return []
  const salesById = Object.fromEntries(
    store.list('sales').map(row => [String(row.id), row]),
  )
  return store.list('customerDebts')
    .filter(row => String(row.customerId) === String(customerId.value))
    .filter(row => Number(row.remainingAmount || 0) > 0)
    .map((row) => {
      const sale = salesById[String(row.saleId)]
      return {
        ...row,
        id: String(row.id),
        date: String(row.date || '').slice(0, 10),
        invoiceNo: String(row.invoiceNo || sale?.invoiceNo || sale?.saleNo || ''),
        paidAmount: Number(row.paidAmount || 0),
        remainingAmount: Number(row.remainingAmount || 0),
        paymentMethod: String(row.paymentMethod || sale?.paymentMethod || '—'),
      }
    })
    .sort((a, b) => b.date.localeCompare(a.date))
})

const selectedDeposit = computed(() => checkoutDepositTotal(
  openDebts.value
    .filter(row => includedDebtIds.value.includes(row.id))
    .map(row => row.remainingAmount),
))
// Cart prices are in the sale currency. Deposit / prior-debt payment is
// settled separately and must not inflate this sale's due amount.
const due = computed(() => checkoutDue(
  checkoutSaleNet(cartSubtotal(cart.value), 0),
))
const isCredit = computed(() => paymentMethod.value === 'Credit')
/** Untouched Paid now pays the grand total in full — a walk-in cash sale
 *  submits without typing the tender (spec §5.11 walk-in rule). */
const paidAmount = computed(() =>
  checkoutPaidNow(paidInput.value, due.value, isCredit.value))
const outstandingAmount = computed(() => checkoutOutstanding(due.value, paidAmount.value))
// Previous debt (ខ្វះមុន): all open debts of the customer before this sale.
const previousDebtTotal = computed(() => roundMoney(
  openDebts.value.reduce((sum, row) => sum + row.remainingAmount, 0),
))
// Outstanding after this sale = current-sale outstanding + previous debt not
// settled at checkout (depositInput is the amount allocated to old debts).
const totalOutstanding = computed(() => roundMoney(
  outstandingAmount.value + Math.max(0, previousDebtTotal.value - Number(depositInput.value || 0)),
))

const dateLabel = computed(() => {
  const now = new Date()
  return new Intl.DateTimeFormat(locale.value === 'km' ? 'km-KH' : 'en-GB', {
    year: '2-digit',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(now)
})

const cashierName = computed(() => String(auth.user?.name || auth.user?.email || 'Cashier'))

/** Add a product to the cart as its OWN line (a second click of the same
 *  product adds ANOTHER line, so each line can carry its own qty and
 *  TEMPORARY invoice extra text), priced from the master record's current
 *  sale price. */
function addProduct(row: Record<string, unknown>) {
  if (returnMode.value) return
  const id = String(row.id)
  const stock = Number(row.quantity || 0)
  if (stock <= 0) {
    toast.add({ title: t('app.pos.outOfStock'), color: 'warning' })
    return
  }
  // Product UOM setup decides the default sale UOM (base when none is default).
  const uoms = productUomOptions(row)
  const selected = uoms.find(uom => uom.isDefault) || uoms.find(uom => uom.isBase) || uoms[0]
  // Product master prices are USD; the cart stores prices in the sale currency.
  const usdPrice = selected ? selected.salePrice : Number(row.salePrice || 0)
  const price = saleCurrency.value === 'KHR' ? usdPrice * saleRate.value : usdPrice
  cart.value.push({
    key: nextLineKey(),
    productId: id,
    name: String(row.name || ''),
    imageUrl: productImageUrl(row),
    availableStock: stock,
    unitPrice: roundMoney(price),
    quantity: 1,
    // Sold-by-area lines bill areaM2 × pieces (QTY = pieces, editable).
    pieces: 1,
    uomId: selected?.uomId,
    uomCode: selected?.code,
    uomSymbol: selected?.symbol,
    uomFactor: selected?.factorToBase ?? 1,
    availableUoms: uoms,
  })
}

/** Add a manual SERVICE line: description + amount, no product and no stock. */
function addServiceLine() {
  if (returnMode.value) return
  cart.value.push(createServiceLine(`service-${crypto.randomUUID()}`))
}

/** Service line description (stored in the cart line's name). */
function updateServiceDescription(lineKey: string, value: string) {
  const line = cart.value.find(item => item.key === lineKey)
  if (!line || !line.isService) return
  line.name = value
}

/** Every service line needs a description and a non-negative amount
 *  (zero is a valid free line). */
function serviceLinesValid(): boolean {
  for (const line of cart.value) {
    if (!line.isService) continue
    if (!line.name.trim()) {
      toast.add({ title: t('app.pos.serviceDescriptionRequired'), color: 'warning' })
      return false
    }
    if (!Number.isFinite(Number(line.unitPrice)) || Number(line.unitPrice) < 0) {
      toast.add({ title: t('app.pos.serviceAmountRequired'), color: 'warning' })
      return false
    }
  }
  return true
}

/** Switch one cart line to another sale UOM of the same product. */
function updateLineUom(lineKey: string, uomId: string) {
  const line = cart.value.find(item => item.key === lineKey)
  if (!line || line.isService) return
  const options = line.availableUoms || []
  const next = options.find(uom => uom.uomId === uomId)
  if (!next) return
  const usdPrice = next.salePrice
  line.uomId = next.uomId
  line.uomCode = next.code
  line.uomSymbol = next.symbol
  line.uomFactor = next.factorToBase
  line.unitPrice = roundMoney(saleCurrency.value === 'KHR' ? usdPrice * saleRate.value : usdPrice)
  // Keep the entered quantity inside the remaining base stock (counting the
  // sibling lines of the same product).
  const max = lineMaxWithSiblings(line)
  if (max <= 0) line.quantity = 1
  else line.quantity = Math.min(line.quantity, max)
}

/**
 * Cart line → POS item payload. A line sold in an alternative UOM sends its
 * base quantity (entered × factor) so inventory stays in the product's base
 * unit, paired with the effective per-base price so the line total is exactly
 * `entered quantity × UOM price`. Sold-by-area lines bill in m² unchanged.
 */
function saleItemPayload(line: PosCartLine) {
  // Manual SERVICE line: description + amount, no product/stock.
  if (line.isService) {
    return {
      description: line.name.trim(),
      quantity: 1,
      unitPrice: line.unitPrice,
    }
  }
  const base = {
    productId: line.productId,
  }
  // Selected sale UOM snapshot (invoice display; area lines bill in m²).
  const uom = lineAreaM2(line) == null && line.uomCode
    ? {
        uomCode: line.uomCode,
        ...(Number(line.uomFactor) > 0 ? { uomFactor: Number(line.uomFactor) } : {}),
      }
    : {}
  if (lineAreaM2(line) != null) {
    return {
      ...base,
      ...(line.note?.trim() ? { description: line.note.trim() } : {}),
      quantity: line.quantity,
      height: line.height,
      width: line.width,
      unitPrice: line.unitPrice,
    }
  }
  const factor = Number(line.uomFactor || 1)
  const baseQuantity = lineBaseQuantity(line)
  const effectivePrice = factor > 0 && factor !== 1 ? line.unitPrice / factor : line.unitPrice
  return {
    ...base,
    ...uom,
    ...(line.note?.trim() ? { description: line.note.trim() } : {}),
    quantity: baseQuantity,
    unitPrice: effectivePrice,
  }
}

/** Typed quantity input from the cart field — clamped to [1, stock left],
 *  counting the other lines of the SAME product (duplicate product lines). */
function setQty(lineKey: string, value: number) {
  const line = cart.value.find(item => item.key === lineKey)
  if (!line) return
  const max = lineMaxWithSiblings(line)
  const next = Math.max(1, Math.min(max, Math.round(Number(value) || 1)))
  line.quantity = next
  if (line.pieces != null) line.pieces = next
}

/** Stock ceiling for one line minus what sibling lines of the same product
 *  already hold (base units). */
function lineMaxWithSiblings(line: PosCartLine): number {
  const used = cart.value
    .filter(item => item !== line && item.productId === line.productId)
    .reduce((sum, item) => sum + lineBaseQuantity(item), 0)
  const stockLeft = Math.max(0, Number(line.availableStock || 0) - used)
  const area = lineAreaM2(line)
  if (area != null && area > 0 && line.pieces != null) {
    return Math.max(0, Math.floor((stockLeft + 1e-9) / area))
  }
  const factor = Number(line.uomFactor || 1)
  if (!(factor > 0)) return stockLeft
  return Math.max(0, Math.floor((stockLeft + 1e-9) / factor))
}

/** TEMPORARY invoice-only extra text for a product line: stored on the cart
 *  line; the backend appends it to the sale item's product-name snapshot. */
function updateNote(lineKey: string, value: string) {
  const line = cart.value.find(item => item.key === lineKey)
  if (!line || line.isService) return
  line.note = value
}

/** Sold-by-area line: when both H and W (metres) are set, the billed m² is
 *  area × pieces; QTY stays the manually editable piece count. */
function updateDimensions(lineKey: string, height?: number, width?: number) {
  const line = cart.value.find(item => item.key === lineKey)
  if (!line || line.isService) return
  setLineDimensions(line, height, width)
}

function updatePrice(lineKey: string, unitPrice: number) {
  const line = cart.value.find(item => item.key === lineKey)
  if (!line) return
  line.unitPrice = Math.max(0, roundMoney(unitPrice))
}

function removeLine(lineKey: string) {
  cart.value = cart.value.filter(line => line.key !== lineKey)
}

function clearCart() {
  cart.value = []
  checkoutIdempotencyKey.value = ''
  paidInput.value = undefined
  customerId.value = undefined
  customerName.value = ''
  customerPhone.value = ''
  customerLocation.value = ''
  includedDebtIds.value = []
  depositInput.value = 0
  paymentMethod.value = 'Cash'
  step.value = 'cart'
}

async function goNext() {
  if (!cart.value.length) return
  if (!serviceLinesValid()) return
  await Promise.all([
    store.fetchList('customers'),
    store.fetchList('customerDebts'),
    store.fetchList('sales'),
  ])
  applyDefaultCustomer()
  step.value = 'checkout'
}

function goBack() {
  if (viewMode.value) {
    void exitViewMode()
    return
  }
  step.value = 'cart'
}

watch(includedDebtIds, () => {
  depositInput.value = selectedDeposit.value
}, { deep: true })

watch(customerId, (id) => {
  includedDebtIds.value = []
  if (!id) {
    customerName.value = ''
    customerPhone.value = ''
    customerLocation.value = ''
    return
  }
  const row = store.get('customers', String(id))
  customerName.value = String(row?.name || '')
  customerPhone.value = String(row?.phone || '')
  customerLocation.value = String(row?.location || row?.address || '')
})

watch(paymentMethod, (method) => {
  if (method === 'Credit') paidInput.value = 0
  else paidInput.value = undefined
})

/** Walk-in customers cannot take debt (spec §5.11): switching to Credit
 *  without a registered customer is blocked with a hint. */
watch(isCredit, (credit) => {
  if (credit && (!customerId.value || isWalkInSelected.value)) {
    toast.add({ title: t('app.pos.creditRequiresCustomer'), color: 'warning' })
    paymentMethod.value = 'Cash'
  }
})

/* ------------------------------ return mode ------------------------------ */

/** Load an original invoice into the POS as a return: preload the returnable
 *  lines (original price, currency/rate, customer) and record
 *  a Sale Return on Submit — never a new sale. */
async function loadReturnSale(saleId: string) {
  returnLoading.value = true
  try {
    await store.fetchList('products')
    const sale = await posCommands.getSale(saleId)
    const productById = new Map(store.list('products').map(row => [String(row.id), row]))
    saleCurrency.value = sale.currency
    exchangeRateInput.value = sale.exchangeRate > 1 ? sale.exchangeRate : undefined
    customerId.value = sale.customerId ? String(sale.customerId) : undefined
    customerName.value = sale.customerName
    returnInvoiceNo.value = sale.invoiceNo
    const lines = saleReturnCartLines(sale, productById)
    if (!lines.length) {
      toast.add({ title: t('app.reports.nothingToReturn'), color: 'warning' })
      await navigateTo('/reports/sales')
      return
    }
    cart.value = lines
    returnMode.value = true
    returnSaleId.value = saleId
    returnReason.value = ''
    returnRestock.value = true
    step.value = 'cart'
  }
  catch (error: unknown) {
    if (!isApiErrorHandled(error)) {
      toast.add({
        title: t('app.pos.returnLoadFailed'),
        description: apiErrorMessage(error, t('app.pos.returnLoadFailed')),
        color: 'error',
      })
    }
  }
  finally {
    returnLoading.value = false
  }
}

function exitReturnMode() {
  returnMode.value = false
  returnSaleId.value = ''
  returnInvoiceNo.value = ''
  returnReason.value = ''
  returnRestock.value = true
  cart.value = []
  customerId.value = undefined
  customerName.value = ''
  step.value = 'cart'
}

/** Submit the return against the original invoice (immutable Sale Return). */
async function completeReturn() {
  if (!returnSaleId.value || !cart.value.length || completing.value) return
  const reason = returnReason.value.trim()
  if (!reason) {
    toast.add({ title: t('app.reports.returnQtyRequired'), color: 'warning' })
    return
  }
  const lines = cart.value
    .filter(line => line.saleItemId && Number(line.quantity) > 0)
    .map(line => ({
      lineId: String(line.saleItemId),
      quantity: Number(line.quantity),
      restock: returnRestock.value,
    }))
  if (!lines.length) {
    toast.add({ title: t('app.reports.returnQtyRequired'), color: 'warning' })
    return
  }
  completing.value = true
  try {
    const result = await posCommands.returnSale({
      saleId: returnSaleId.value,
      reason,
      lines,
    })
    toast.add({
      title: `${t('app.reports.returnSaved')} · ${String(result.returnNo || '')}`,
      color: 'success',
    })
    void store.fetchList('products')
    void store.fetchList('sales')
    void store.fetchList('stockMovements')
    const invoiceNo = returnInvoiceNo.value
    const saleId = returnSaleId.value
    exitReturnMode()
    await navigateTo(`/reports/sales?q=${encodeURIComponent(invoiceNo || saleId)}`)
  }
  catch (error: unknown) {
    if (!isApiErrorHandled(error)) {
      toast.add({
        title: t('app.reports.returnFailed'),
        description: apiErrorMessage(error, t('app.reports.returnFailed')),
        color: 'error',
      })
    }
  }
  finally {
    completing.value = false
  }
}

/* ------------------------------- edit mode ------------------------------- */

/** Load an existing invoice into the POS for editing: original lines, prices,
 *  currency/rate and customer. Submit re-saves via PATCH. */
async function loadEditSale(saleId: string) {
  editLoading.value = true
  try {
    await store.fetchList('products')
    const sale = await posCommands.getSale(saleId)
    const productById = new Map(store.list('products').map(row => [String(row.id), row]))
    saleCurrency.value = sale.currency
    exchangeRateInput.value = sale.exchangeRate > 1 ? sale.exchangeRate : undefined
    customerId.value = sale.customerId ? String(sale.customerId) : undefined
    customerName.value = sale.customerName
    editInvoiceNo.value = sale.invoiceNo
    cart.value = saleEditCartLines(sale, productById)
    editNote.value = sale.note || ''
    paymentMethod.value = SALE_METHOD_TO_UI[sale.paymentMethod] || 'Cash'
    // The paymentMethod watcher clears the tender input; set it after the
    // watcher flush so the saved paid amount survives.
    await nextTick()
    paidInput.value = Number(sale.paidAmount || 0) > 0 ? Number(sale.paidAmount) : undefined
    editMode.value = true
    editSaleId.value = saleId
    step.value = 'cart'
  }
  catch (error: unknown) {
    if (!isApiErrorHandled(error)) {
      toast.add({
        title: t('app.pos.updateFailed'),
        description: apiErrorMessage(error, t('app.pos.updateFailed')),
        color: 'error',
      })
    }
    await navigateTo('/reports/sales')
  }
  finally {
    editLoading.value = false
  }
}

function exitEditMode() {
  editMode.value = false
  editSaleId.value = ''
  editInvoiceNo.value = ''
  editNote.value = ''
  cart.value = []
  customerId.value = undefined
  customerName.value = ''
  step.value = 'cart'
}

/** Load an invoice into checkout for view-only detail (Sales Report Sale No). */
async function loadViewSale(saleId: string) {
  editLoading.value = true
  try {
    await store.fetchList('products')
    const sale = await posCommands.getSale(saleId)
    const productById = new Map(store.list('products').map(row => [String(row.id), row]))
    saleCurrency.value = sale.currency
    exchangeRateInput.value = sale.exchangeRate > 1 ? sale.exchangeRate : undefined
    customerId.value = sale.customerId ? String(sale.customerId) : undefined
    customerName.value = sale.customerName
    viewInvoiceNo.value = sale.invoiceNo
    cart.value = saleEditCartLines(sale, productById)
    editNote.value = sale.note || ''
    paymentMethod.value = SALE_METHOD_TO_UI[sale.paymentMethod] || 'Cash'
    await nextTick()
    paidInput.value = Number(sale.paidAmount || 0) > 0 ? Number(sale.paidAmount) : undefined
    viewMode.value = true
    viewSaleId.value = saleId
    void store.fetchList('customers')
    void store.fetchList('customerDebts')
    step.value = 'checkout'
  }
  catch (error: unknown) {
    if (!isApiErrorHandled(error)) {
      toast.add({
        title: t('app.pos.viewLoadFailed'),
        description: apiErrorMessage(error, t('app.pos.viewLoadFailed')),
        color: 'error',
      })
    }
    await navigateTo('/reports/sales')
  }
  finally {
    editLoading.value = false
  }
}

async function exitViewMode() {
  viewMode.value = false
  viewSaleId.value = ''
  viewInvoiceNo.value = ''
  editNote.value = ''
  cart.value = []
  customerId.value = undefined
  customerName.value = ''
  step.value = 'cart'
  await navigateTo('/reports/sales')
}

/** View-only invoice → edit mode, reusing the already-loaded lines/prices. */
function editFromView() {
  if (!viewSaleId.value || !canOperate.value) return
  editMode.value = true
  editSaleId.value = viewSaleId.value
  editInvoiceNo.value = viewInvoiceNo.value
  viewMode.value = false
  viewSaleId.value = ''
  viewInvoiceNo.value = ''
  step.value = 'cart'
}

/** Save the edited invoice (reverse + reapply on the backend). */
async function saveEditSale() {
  if (!editSaleId.value || !cart.value.length || !canOperate.value || completing.value) return
  if (!serviceLinesValid()) return
  if (saleCurrency.value === 'KHR' && saleRate.value <= 0) {
    toast.add({ title: t('app.pos.exchangeRateRequired'), color: 'warning' })
    return
  }
  completing.value = true
  try {
    await posCommands.updateSale({
      saleId: editSaleId.value,
      customerId: customerId.value ? String(customerId.value) : null,
      customerName: customerName.value || null,
      items: cart.value.map(saleItemPayload),
      paymentMethod: paymentMethod.value,
      paidAmount: paidAmount.value,
      note: editNote.value || null,
      currency: saleCurrency.value,
      exchangeRate: saleRate.value,
    })
    toast.add({
      title: `${t('app.pos.saleUpdated')} · ${editInvoiceNo.value}`,
      color: 'success',
    })
    void store.fetchList('products')
    void store.fetchList('sales')
    void store.fetchList('customerDebts')
    void store.fetchList('stockMovements')
    const invoice = editInvoiceNo.value
    exitEditMode()
    await navigateTo(`/reports/sales?q=${encodeURIComponent(invoice)}`)
  }
  catch (error: unknown) {
    if (!isApiErrorHandled(error)) {
      toast.add({
        title: t('app.pos.updateFailed'),
        description: apiErrorMessage(error, t('app.pos.updateFailed')),
        color: 'error',
      })
    }
  }
  finally {
    completing.value = false
  }
}

/** Checkout keypad confirmed: capture the amount paid, then submit the sale. */
function onPaymentConfirm(amount: number) {
  paidInput.value = Number.isFinite(amount) ? amount : undefined
  void completeSale()
}

/** Checkout retry key: fresh per new sale, reused on submit retries. */
const checkoutIdempotencyKey = ref('')

async function completeSale() {
  if (returnMode.value) {
    await completeReturn()
    return
  }
  if (editMode.value) {
    await saveEditSale()
    return
  }
  if (!cart.value.length || !canOperate.value || completing.value) return
  if (!serviceLinesValid()) return
  if (outstandingAmount.value > 0 && !customerId.value) {
    toast.add({ title: t('app.pos.creditRequiresCustomer'), color: 'warning' })
    return
  }
  if (saleCurrency.value === 'KHR' && saleRate.value <= 0) {
    toast.add({ title: t('app.pos.exchangeRateRequired'), color: 'warning' })
    return
  }
  completing.value = true
  try {
    // One key per checkout attempt: a network retry reuses the key so the
    // backend returns the original invoice instead of a duplicate (spec §3.5).
    if (saleCurrency.value === 'USD') {
      const rate = await invoiceExchangeRate(exchangeRateInput.value)
      if (!rate) return
      exchangeRateInput.value = rate
    }
    checkoutIdempotencyKey.value = checkoutIdempotencyKey.value || crypto.randomUUID()
    const snapshot = cart.value.map(line => ({ ...line }))
    const sale = await posCommands.completeSale({
      customerId: customerId.value ? String(customerId.value) : null,
      customerName: customerName.value || null,
      items: cart.value.map(saleItemPayload),
      paymentMethod: paymentMethod.value,
      paidAmount: paidAmount.value,
      deposit: depositInput.value,
      includedDebtIds: includedDebtIds.value,
      currency: saleCurrency.value,
      exchangeRate: saleRate.value,
      idempotencyKey: checkoutIdempotencyKey.value,
    })
    lastSaleNo.value = String(sale.invoiceNo || sale.saleNo || '')
    lastSaleId.value = String(sale.id || '')
    // Invoice payload comes from the sale receipt contract
    // (GET /pos/sales/{id}/receipt). Falls back to the
    // cart snapshot if the receipt cannot be read. No invoice.pdf call.
    let printLines: SaleInvoicePrintInput['lines'] = snapshot
    let savedPrintInput: SaleInvoicePrintInput | undefined
    try {
      const receipt = await posCommands.getSaleReceipt(lastSaleId.value)
      savedPrintInput = saleReceiptPrintInput(receipt, shopName.value)
      // Stored quantities are BASE units; show the selected sale UOM on the
      // paper (entered qty = base ÷ factor, unit price = per-base × factor).
      printLines = receipt.items.map(item => ({
        name: item.name,
        quantity: uomDisplayQuantity(Number(item.quantity || 0), item.uomFactor),
        uomCode: item.uomCode,
        height: item.height,
        width: item.width,
        areaM2: item.areaM2,
        unitPrice: uomDisplayUnitPrice(Number(item.unitPrice || 0), item.uomFactor),
        lineTotal: item.total,
      }))
    }
    catch {
      // Keep the snapshot lines — printing must not fail because of the receipt.
    }
    const printInput: SaleInvoicePrintInput = {
      shopName: shopName.value,
      invoiceNo: lastSaleNo.value,
      dateLabel: dateLabel.value,
      customerName: customerName.value || String(sale.customer || t('app.pos.walkIn')),
      cashier: cashierName.value,
      // Everything in the print payload is in the sale currency.
      currency: saleCurrency.value,
      lines: printLines,
      previousDebtAmount: previousDebtTotal.value,
      depositAmount: paidAmount.value,
      outstandingAmount: totalOutstanding.value,
      exchangeRate: saleRate.value,
      ...savedPrintInput,
      logoUrl: shopLogoUrl.value || undefined,
      businessName: shopName.value,
      businessAddress: shopAddress.value || undefined,
      businessDescription: shopDescription.value || undefined,
      businessPhone: shopPhone.value || undefined,
      customerAddress: customerLocation.value || undefined,
      customerPhone: customerPhone.value || undefined,
      style: invoiceStyle.value,
    }
    toast.add({
      title: `${t('app.pos.saleCompleted')} · ${lastSaleNo.value}`,
      color: 'success',
    })
    cart.value = []
    checkoutIdempotencyKey.value = ''
    paidInput.value = undefined
    customerId.value = undefined
    customerName.value = ''
    customerPhone.value = ''
    customerLocation.value = ''
    includedDebtIds.value = []
    depositInput.value = 0
    paymentMethod.value = 'Cash'
    saleCurrency.value = 'USD'
    exchangeRateInput.value = undefined
    step.value = 'cart'
    void store.fetchList('products')
    void store.fetchList('sales')
    void store.fetchList('customers')
    void store.fetchList('customerDebts')
    void store.fetchList('stockMovements')
    // Print immediately: the browser print dialog opens with the saved
    // receipt snapshot — no in-app preview step. Printing always uses that
    // saved document, never the in-memory cart.
    try {
      await printSaleInvoice(printInput)
    }
    catch {
      // ignore — the sale is already saved; it can be reprinted from Sales Report
    }
    lastSaleNo.value = ''
    lastSaleId.value = ''
  }
  catch (error: unknown) {
    if (!isApiErrorHandled(error)) {
      toast.add({
        title: t('app.pos.saleFailed'),
        description: apiErrorMessage(error, t('app.pos.saleFailed')),
        color: 'error',
      })
    }
  }
  finally {
    completing.value = false
  }
}

</script>

<template>
  <div class="flex h-full min-h-0 flex-1 flex-col overflow-hidden">
    <div
      v-if="returnMode"
      class="flex flex-wrap items-center gap-2 border-b border-warning/40 bg-warning/10 px-3 py-1.5 text-sm font-medium text-warning"
    >
      <UIcon name="i-lucide-undo-2" class="size-4" />
      <span>{{ t('app.pos.returnMode') }}</span>
      <span v-if="returnInvoiceNo" class="text-muted">· {{ returnInvoiceNo }}</span>
      <UButton
        class="ms-auto"
        color="neutral"
        variant="ghost"
        size="xs"
        icon="i-lucide-x"
        :label="t('common.cancel')"
        @click="exitReturnMode"
      />
    </div>

    <div
      v-if="viewMode"
      class="flex flex-wrap items-center gap-2 border-b border-info/40 bg-info/10 px-3 py-1.5 text-sm font-medium text-info"
    >
      <UIcon name="i-lucide-eye" class="size-4" />
      <span>{{ t('app.pos.viewMode') }}</span>
      <span v-if="viewInvoiceNo" class="text-muted">· {{ viewInvoiceNo }}</span>
      <UButton
        v-if="canOperate"
        class="ms-auto"
        color="primary"
        variant="soft"
        size="xs"
        icon="i-lucide-pencil"
        :label="t('app.reports.edit')"
        @click="editFromView"
      />
      <UButton
        :class="canOperate ? '' : 'ms-auto'"
        color="neutral"
        variant="ghost"
        size="xs"
        icon="i-lucide-x"
        :label="t('common.close')"
        @click="exitViewMode"
      />
    </div>

    <div
      v-if="editMode"
      class="flex flex-wrap items-center gap-2 border-b border-primary/40 bg-primary/10 px-3 py-1.5 text-sm font-medium text-primary"
    >
      <UIcon name="i-lucide-pencil" class="size-4" />
      <span>{{ t('app.pos.editMode') }}</span>
      <span v-if="editInvoiceNo" class="text-muted">· {{ editInvoiceNo }}</span>
      <UButton
        class="ms-auto"
        color="neutral"
        variant="ghost"
        size="xs"
        icon="i-lucide-x"
        :label="t('common.cancel')"
        @click="exitEditMode"
      />
    </div>

    <div
      v-if="step === 'cart'"
      class="flex h-full min-h-0 flex-1 flex-col gap-3 overflow-hidden p-3 lg:flex-row"
    >
      <PosProductBrowser
        v-model:search="search"
        v-model:category-id="categoryId"
        :products="products"
        :categories="categoryOptions"
        :currency="currency"
        :disabled="!canOperate || returnMode"
        @add="addProduct"
      />
      <PosCartPanel
        :cart="cart"
        :sale-currency="saleCurrency"
        :disabled="!canOperate"
        :return-mode="returnMode"
        @set-qty="setQty"
        @add-service="addServiceLine"
        @update-description="updateServiceDescription"
        @update-note="updateNote"
        @update-dimensions="updateDimensions"
        @update-price="updatePrice"
        @update-sale-currency="onSaleCurrencyRequested"
        @select-uom="updateLineUom"
        @remove="removeLine"
        @clear="clearCart"
        @back="leavePos"
        @next="goNext"
      />
    </div>

    <PosCheckoutPanel
      v-else
      v-model:customer-id="customerId"
      v-model:customer-name="customerName"
      v-model:payment-method="paymentMethod"
      v-model:paid-input="paidInput"
      v-model:deposit-input="depositInput"
      v-model:included-debt-ids="includedDebtIds"
        :additional-charge="additionalCharge"
        :additional-charge-editable="!editMode"
      :customer-phone="customerPhone"
      :customer-location="customerLocation"
      :sale-currency="saleCurrency"
      :cart="cart"
      :currency="currency"
      :debts="openDebts"
      :customer-options="customerOptions"
      :can-operate="canOperate && !viewMode"
      :completing="completing"
      :disabled="viewMode || !canOperate"
      :view-mode="viewMode"
      :return-mode="returnMode"
      :return-reason="returnReason"
      :return-restock="returnRestock"
      @update:return-reason="returnReason = $event"
      @update:return-restock="returnRestock = $event"
      @back="goBack"
        @update:additional-charge="updateAdditionalCharge"
      @complete="completeSale"
      @pay="onPaymentConfirm"
    />

    <!-- Shared KHR exchange-rate dialog: opened when the cart currency
         switches to KHR without a known rate. -->
    <CommonAppExchangeRateDialog
      v-model:open="exchangeRateDialogOpen"
      @confirm="onConfirmSaleRate"
    />
  </div>
</template>

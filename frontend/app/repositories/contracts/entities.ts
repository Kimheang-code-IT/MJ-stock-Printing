import type { ApiMeta } from '~/types/mj/common'
import type { AppRecord } from '~/config/admin-seed'

/** Query translation of the workspace list controls into named API parameters. */
export interface EntityListQuery {
  q?: string
  page?: number
  limit?: number
  sort?: string
  status?: string
  startDate?: string
  endDate?: string
  customerId?: string
  supplierId?: string
  productId?: string
  /** Exact purchase lookup for document editing/viewing across all dates. */
  transactionId?: string
  paymentMethod?: string
  /** Staff user filter (debt reports: the sale cashier / Stock In creator). */
  userId?: string
  type?: string
  /** Document-currency filter for the debt reports (USD | KHR). */
  currency?: string
}

export interface EntityListResult<T extends object = AppRecord> {
  items: T[]
  meta: ApiMeta | null
}

/** Typed CRUD contract shared by every `/api/v1` entity collection. */
export interface EntityRepository {
  list(collection: string, query?: EntityListQuery): Promise<EntityListResult>
  get(collection: string, id: string): Promise<AppRecord | null>
  create(collection: string, input: Record<string, unknown>): Promise<AppRecord>
  update(collection: string, id: string, input: Record<string, unknown>): Promise<AppRecord>
  remove(collection: string, id: string): Promise<void>
  setStatus?(collection: string, id: string, status: string): Promise<AppRecord>
}

export interface PosSaleItemInput {
  /** Product line id — omitted for a manual SERVICE line. */
  productId?: string | null
  /** Manual SERVICE line: free-text description (no product, no stock).
   *  PRODUCT line: optional TEMPORARY extra text appended to the invoice
   *  item name snapshot — the real product name is never updated. */
  description?: string
  quantity: number
  /** Selected sale UOM snapshot for the invoice (code + base units per 1 unit). */
  uomCode?: string
  uomFactor?: number
  /** Sold-by-area dimensions in metres; when both are set quantity = height × width (m²). */
  height?: number
  width?: number
  /** Optional override; when omitted the product sale price is used. */
  unitPrice?: number
}

export interface PosCompleteSaleInput {
  customerId?: string | null
  customerName?: string | null
  items: PosSaleItemInput[]
  paymentMethod: string
  paidAmount: number
  note?: string | null
  /** Open customer-debt rows settled from `deposit` (separate from paidAmount). */
  includedDebtIds?: string[]
  /** Budget for settling selected prior debts — not part of sale grand total. */
  deposit?: number
  /** Document currency: every amount sent is in THIS currency (USD | KHR). */
  currency?: 'USD' | 'KHR'
  /** Exchange rate applied (KHR per 1 USD) — 1 for USD documents. */
  exchangeRate?: number
  /** Client retry key: repeating the same checkout returns the original invoice. */
  idempotencyKey?: string | null
}

/** Movement-kind filter for the product history dialog (Current Stock is display-only). */
export type StockHistoryKind = 'stock_in' | 'stock_out' | 'damage'

/** One product-scoped stock movement row (UI camelCase; GET /stock/products/{id}/history). */
export interface ProductHistoryRow {
  id: string
  date: string
  /** Backend movement label, e.g. 'Stock In' / 'Sale' / 'Damage'. */
  type: string
  /** Signed quantity (negative = stock out). */
  quantity: number
  /** Product name snapshot for the Stock In / Stock Out dialogs. */
  product: string
  /** Per-unit price (cost for stock in; sale price for stock out). */
  unitPrice: number
  reference: string
  /** Movement linkage: 'sale' rows can open their POS invoice detail. */
  referenceType: string
  referenceId: string
  invoiceAvailable?: boolean
  user: string
  note: string
  kind: StockHistoryKind
}

/** One Stock In cost lot of a product (UI camelCase; GET /stock/products/{id}/cost-history). */
export interface ProductCostHistoryRow {
  id: string
  date: string
  product: string
  unitCost: number
  quantity: number
  /** quantity × unitCost (decimal-safe). */
  amount: number
  /** 1 = oldest lot, incremented per newer lot; displayed newest first. */
  version: number
  documentNo: string
}

/** Query accepted by the product-scoped history / price dialogs. */
export interface ProductScopedQuery {
  q?: string
  startDate?: string
  endDate?: string
  page?: number
  limit?: number
  /** Disambiguates cancelPrevious keys when several panels load the same product. */
  requestScope?: string
}

/** Read-only product-scoped queries used by the Stock list dialogs. */
export interface StockQueryRepository {
  /** Movement history of one product; `type` filters by dialog kind. */
  listProductHistory(productId: string, query?: ProductScopedQuery & { type?: StockHistoryKind }): Promise<EntityListResult<ProductHistoryRow>>
  /** Stock In cost lots of one product (versions assigned oldest → newest). */
  listProductCostHistory(productId: string, query?: ProductScopedQuery): Promise<EntityListResult<ProductCostHistoryRow>>
  /** Invoice detail behind one SALE movement (Stock Out dialog click-through); null when not a sale. */
  getMovementInvoice(movementId: string): Promise<SaleReceipt | null>
}

/** One original sale line for POS return mode (GET /pos/sales/{id}). */
export interface SaleDetailItem {
  /** Sale-item id — the `lineId` the Sale Return API expects. */
  id: string
  /** NULL marks a manual SERVICE line (description in `name`). */
  productId: string | null
  name: string
  /** Sold-by-area dimensions (metres) when the line was sold by area. */
  height?: number
  width?: number
  /** Derived area in m² (height × width) when the line was sold by area. */
  areaM2?: number
  /** Sold quantity (product's BASE unit). */
  quantity: number
  returnedQuantity: number
  /** Selected sale UOM snapshot (code + base units per 1 selected unit). */
  uomCode?: string
  uomFactor?: number
  unitPrice: number
  lineTotal: number
}

/** Original sale loaded into POS return mode (returnable lines + doc context). */
export interface SaleDetail {
  id: string
  invoiceNo: string
  customerId: string | null
  customerName: string
  currency: 'USD' | 'KHR'
  exchangeRate: number
  items: SaleDetailItem[]
  /** Saved checkout fields (canonical tender + amounts) — loaded by POS edit. */
  paymentMethod: string
  paymentStatus: string
  subtotal: number
  deliveryPrice: number
  paidAmount: number
  debtAmount: number
  note: string
  dueDate: string | null
}

/** Printable receipt payload for a completed sale (no PDF/MinIO required). */
export interface SaleReceipt {
  saleId: string
  saleNo: string
  invoiceNo: string
  date: string
  customer: string
  cashier: string
  paymentMethod: string
  note: string
  items: Array<{
    name: string
    /** Base-unit quantity (entered = base ÷ uomFactor on the paper). */
    quantity: number
    height?: number
    width?: number
    areaM2?: number
    /** Selected sale UOM snapshot (code + base units per 1 selected unit). */
    uomCode?: string
    uomFactor?: number
    unitPrice: number
    total: number
  }>
  subtotal: number
  deliveryPrice: number
  deposit: number
  total: number
  paidAmount: number
  remaining: number
  /** Currency snapshot of the sale (defaults to USD). */
  currency?: string
  /** Exchange rate snapshot as 1 USD = X KHR (when recorded). */
  exchangeRate?: number
  /** Customer contact snapshot for the printed invoice. */
  customerPhone?: string
  customerAddress?: string
  /** Invoice footer note from settings (invoice.footer / receipt footer). */
  notes?: string
}

/** One line of a complete Purchase (Stock In) basket: a stock product. */
export interface PurchaseLineInput {
  productId: string | null
  quantity: number
  /** Unit cost per unit (per selected unit on the UI; converted to the
   *  product's base unit before sending). */
  unitCost?: number
  /** Sold-by-area purchase line: Height × Width (metres) becomes the quantity (m²). */
  height?: number
  width?: number
}

/**
 * Operational commands for POS checkout. Implementations must treat the whole
 * checkout as one transaction on the backend side (sale + items + payment or
 * debt + stock movements + document number + audit entry).
 */
export interface PosCommandRepository {
  completeSale(input: PosCompleteSaleInput): Promise<AppRecord>
  /**
   * Edit a completed sale (PATCH /pos/sales/{id}): the backend reverses the
   * original stock (append-only compensating movements) and re-applies the new
   * lines/prices; customer + recorded payments stay, the customer
   * debt is recalculated.
   */
  updateSale(input: PosCompleteSaleInput & { saleId: string }): Promise<AppRecord>
  /**
   * Complete purchase via Stock In: every product line is stored on ONE
   * stock-in document (items[], supplier, paid amount → supplier debt for the
   * unpaid balance, payment row, stock movements, audit) in one transaction.
   */
  createPurchase(input: {
    lines: PurchaseLineInput[]
    supplierId?: string | null
    /** Amount paid now (0…grand total; unpaid balance becomes supplier debt). */
    paidAmount?: number
    /** Payment label for the recorded payment row (CASH | BANK_QR). */
    paymentMethod?: string
    /** Document-level tax added to the line subtotal. */
    taxAmount?: number
    /** Document currency: every amount is in THIS currency (USD | KHR). */
    currency?: 'USD' | 'KHR'
    /** Exchange rate applied (KHR per 1 USD) — 1 for USD documents. */
    exchangeRate?: number
    /** Transaction date (ISO) recorded on the Stock In document. */
    transactionDate?: string | null
    note?: string | null
    /** Client retry key: repeating the same confirmation returns the original document. */
    idempotencyKey?: string | null
    /** Cross-currency tender: the money handed over in `paymentCurrency`. */
    paymentCurrency?: 'USD' | 'KHR' | null
    /** Cash actually handed over, in `paymentCurrency`. */
    tenderedAmount?: number | null
  }): Promise<AppRecord>
  /**
   * Edit a confirmed purchase/Stock In (PATCH /stock/in/{id}): the backend
   * reverses the original receipt and re-applies the new lines; supplier +
   * payments stay, the supplier debt is recalculated.
   */
  updatePurchase(input: {
    stockInId: string
    lines: PurchaseLineInput[]
    taxAmount?: number
    currency?: 'USD' | 'KHR'
    exchangeRate?: number
    note?: string | null
    referenceNo?: string | null
    transactionDate?: string | null
    /** Cross-currency tender for the recorded payment row. */
    paymentCurrency?: 'USD' | 'KHR' | null
    tenderedAmount?: number | null
  }): Promise<AppRecord>
  /**
   * Save a DRAFT purchase (POST /stock/in/drafts): header + lines only —
   * no stock movement, no payment row, no supplier debt, no final number.
   */
  createPurchaseDraft(input: {
    lines: PurchaseLineInput[]
    supplierId?: string | null
    paidAmount?: number
    paymentMethod?: string
    taxAmount?: number
    currency?: 'USD' | 'KHR'
    exchangeRate?: number
    transactionDate?: string | null
    note?: string | null
    /** Retry key so a repeated save returns the same draft. */
    idempotencyKey?: string | null
  }): Promise<AppRecord>
  /** Edit a DRAFT purchase in place (PATCH /stock/in/{id}/draft). */
  updatePurchaseDraft(input: {
    draftId: string
    lines: PurchaseLineInput[]
    supplierId?: string | null
    paidAmount?: number
    paymentMethod?: string
    taxAmount?: number
    currency?: 'USD' | 'KHR'
    exchangeRate?: number
    transactionDate?: string | null
    note?: string | null
  }): Promise<AppRecord>
  /** Confirm a DRAFT exactly once (atomic posting + final document number). */
  confirmPurchaseDraft(input: {
    draftId: string
    paidAmount?: number | null
    paymentMethod?: string | null
    currency?: 'USD' | 'KHR' | null
    exchangeRate?: number | null
  }): Promise<AppRecord>
  /** Cancel a DRAFT with a mandatory reason (audited). */
  cancelPurchaseDraft(input: { draftId: string, reason: string }): Promise<AppRecord>
  /**
   * Reverse an erroneous payment (POST /pos/payments/{id}/reverse): the
   * original row is preserved and one compensating negative entry is posted.
   */
  reversePayment(input: { paymentId: string, reason: string }): Promise<AppRecord>
  /** Reverse Back a recorded sale return (POST /pos/sale-returns/{id}/reverse). */
  reverseSaleReturn(input: { returnId: string, reason: string }): Promise<AppRecord>
  /** Reverse Back a recorded purchase return (POST /stock/purchase-returns/{id}/reverse). */
  reversePurchaseReturn(input: { returnId: string, reason: string }): Promise<AppRecord>
  createStockOperation(input: {
    type: 'stock_in' | 'adjustment' | 'damage'
    productId: string
    quantity: number
    note?: string | null
    /** Unit cost (Stock In). */
    unitCost?: number
    /** Stock In = purchase: supplier for the purchase / debt (optional). */
    supplierId?: string | null
    /** Amount paid now (0…line total; unpaid balance becomes supplier debt). */
    paidAmount?: number
    /** Payment label for the recorded payment row (CASH | BANK_QR). */
    paymentMethod?: string
  }): Promise<AppRecord>
  payCustomerDebt(input: {
    customerId: string
    /** When known, the backend path is POST /customers/{id}/debts/{debt_id}/payments. */
    debtId?: string
    amount: number
    paymentMethod: string
    reference?: string | null
    /** Cross-currency tender (1 USD = X KHR). */
    paymentCurrency?: 'USD' | 'KHR' | null
    exchangeRate?: number | null
    tenderedAmount?: number | null
  }): Promise<AppRecord>
  paySupplierDebt(input: {
    supplierId: string
    /** When known, the backend path is POST /suppliers/{id}/debts/{debt_id}/payments. */
    debtId?: string
    amount: number
    paymentMethod: string
    reference?: string | null
    /** Cross-currency tender (1 USD = X KHR). */
    paymentCurrency?: 'USD' | 'KHR' | null
    exchangeRate?: number | null
    tenderedAmount?: number | null
  }): Promise<AppRecord>
  /** Printable receipt payload derived from the stored sale. */
  getSaleReceipt(saleId: string): Promise<SaleReceipt>
  /** Original sale (lines + currency + customer) loaded into POS return mode. */
  getSale(saleId: string): Promise<SaleDetail>
  /** Customer return against a confirmed sale (POST /pos/sales/{id}/return). */
  returnSale(input: {
    saleId: string
    reason: string
    lines: Array<{ lineId: string, quantity: number, restock: boolean }>
  }): Promise<AppRecord>
  /** Supplier return against a confirmed Stock In (POST /stock/in/{id}/return). */
  returnPurchase(input: {
    stockInId: string
    reason: string
    lines: Array<{ lineId: string, quantity: number }>
  }): Promise<AppRecord>
}

/**
 * Business Summary snapshot for the dashboard (spec section 2.1.1).
 *
 * Mirrors GET /api/v1/dashboard/summary (backend `cards` + `summary` +
 * `extras` blocks). `grossProfit` / `netIncome` are `null` when the viewer
 * lacks the profit permission. Money values are decimal-safe numbers.
 */
export interface DashboardSummary {
  productsTotal: number
  lowStockCount: number
  outOfStockCount: number
  salesToday: number
  salesTodayAmount: number
  salesThisMonth: number
  salesThisMonthAmount: number
  income: number
  expense: number
  grossProfit: number | null
  netIncome: number | null
  customerDebt: number
  supplierDebt: number
  damageLoss: number
  salesByDay: Array<{ date: string, count: number }>
  incomeByDay: Array<{ date: string, amount: number }>
  expenseByDay: Array<{ date: string, amount: number }>
  /** End-of-day outstanding customer debt (AR only, USD-normalized). */
  debtByDay: Array<{ date: string, amount: number }>
  /** End-of-day outstanding supplier debt (AP only, USD-normalized). */
  supplierDebtByDay: Array<{ date: string, amount: number }>
  startDate?: string | null
  endDate?: string | null
}

export interface FinanceSummary {
  income: number
  expense: number
  net: number
  outstanding: number
  startDate?: string | null
  endDate?: string | null
}

export type FinanceEntryType = 'income' | 'expense'

/**
 * One combined Finance Report ledger row (spec: Finance Report is an income
 * & expense table, not a chart). Income rows are system-derived from
 * confirmed POS sales / paid amounts; expense rows are user-managed
 * operating expenses. No chart, no standalone expense page.
 */
export interface FinanceEntry {
  id: string
  date: string
  type: FinanceEntryType
  /** Income: sale / invoice number. Expense: optional document reference. */
  reference: string
  /** Income: source label (e.g. Sales). Expense: operating category. */
  category: string
  description: string
  amount: number
  paymentMethod: string
  /** Document currency of the row (USD | KHR). */
  currency: string
  /** Exchange rate applied (KHR per 1 USD) — used for USD normalization. */
  exchangeRate: number
  user: string
}

export interface FinanceExpenseInput {
  date: string
  category: string
  description: string
  /** Must be > 0. */
  amount: number
  paymentMethod: string
  reference?: string | null
  /** Document currency: amount is in THIS currency (USD | KHR). */
  currency?: 'USD' | 'KHR'
  /** Exchange rate applied (KHR per 1 USD) — 1 for USD documents. */
  exchangeRate?: number
  user?: string
}

export interface FinanceRepository {
  dashboard(startDate?: string, endDate?: string, requestKey?: string): Promise<DashboardSummary>
  financeSummary(startDate?: string, endDate?: string): Promise<FinanceSummary>
  /** Combined income + expense rows for the Finance table (date-filtered). */
  entries(startDate?: string, endDate?: string): Promise<FinanceEntry[]>
  /** Create an operating expense via the Add Expense modal (Finance only). */
  createExpense(input: FinanceExpenseInput): Promise<FinanceEntry>
  /** Close an accounting period (POST /admin/accounting-periods/{id}/close). */
  closeAccountingPeriod(periodId: string): Promise<AppRecord>
  /** Reopen a closed period (POST /admin/accounting-periods/{id}/reopen). */
  reopenAccountingPeriod(periodId: string, reason: string): Promise<AppRecord>
}

export interface SearchHitItem {
  id: string
  type: string
  title: string
  subtitle?: string | null
  url: string
}

export interface SearchRepository {
  search(q: string, limit?: number): Promise<SearchHitItem[]>
}

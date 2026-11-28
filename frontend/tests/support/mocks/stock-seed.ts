import type { AppRecord } from '~/config/admin-seed'
import { createId, dateOnly, daysAgo } from './seed'

/**
 * Deterministic mock catalogue for the Stock & POS vertical slice.
 * Records are plain `AppRecord`s so the generic list/detail/module views and
 * the entity repository can consume them without collection-specific logic.
 */

function pick<T>(items: readonly T[], i: number): T {
  return items[i % items.length]!
}

export const categories: AppRecord[] = [
  { id: 'cat1', code: 'CAT-001', name: 'Soft Drinks', description: 'Bottled and canned beverages.', status: 'Active', productCount: 4, createdAt: daysAgo(120) },
  { id: 'cat2', code: 'CAT-002', name: 'Snacks', description: 'Packaged snacks and biscuits.', status: 'Active', productCount: 3, createdAt: daysAgo(118) },
  { id: 'cat3', code: 'CAT-003', name: 'Household', description: 'Cleaning and household supplies.', status: 'Active', productCount: 3, createdAt: daysAgo(100) },
  { id: 'cat4', code: 'CAT-004', name: 'Personal Care', description: 'Soaps, shampoo and hygiene products.', status: 'Active', productCount: 3, createdAt: daysAgo(96) },
  { id: 'cat5', code: 'CAT-005', name: 'Dairy', description: 'Milk, cheese and chilled products.', status: 'Active', productCount: 3, createdAt: daysAgo(90) },
  { id: 'cat6', code: 'CAT-006', name: 'Stationery', description: 'School and office supplies.', status: 'Inactive', productCount: 1, createdAt: daysAgo(80) },
]

export const brands: AppRecord[] = [
  { id: 'br1', code: 'BR-001', name: 'Coca-Cola', description: 'Global beverage brand.', status: 'Active', productCount: 2, createdAt: daysAgo(110) },
  { id: 'br2', code: 'BR-002', name: 'Mama', description: 'Instant noodles and snacks.', status: 'Active', productCount: 1, createdAt: daysAgo(108) },
  { id: 'br3', code: 'BR-003', name: 'Sunlight', description: 'Household cleaning products.', status: 'Active', productCount: 1, createdAt: daysAgo(105) },
  { id: 'br4', code: 'BR-004', name: 'Lifebuoy', description: 'Personal care and hygiene.', status: 'Active', productCount: 1, createdAt: daysAgo(99) },
  { id: 'br5', code: 'BR-005', name: 'Mead Johnson', description: 'Dairy and nutrition products.', status: 'Active', productCount: 1, createdAt: daysAgo(95) },
  { id: 'br6', code: 'BR-006', name: 'Pilot', description: 'Stationery and writing supplies.', status: 'Inactive', productCount: 1, createdAt: daysAgo(85) },
]

export const brandById = (id: string) => brands.find(brand => brand.id === id)

export const suppliers: AppRecord[] = [
  { id: 'sup1', code: 'SUP-0001', name: 'Angkor Wholesale Co.', phone: '012 345 678', location: 'Phnom Penh, St. 271', address: 'Phnom Penh, St. 271', status: 'Active', totalDebt: 1850, createdAt: daysAgo(200) },
  { id: 'sup2', code: 'SUP-0002', name: 'Mekong Trading', phone: '097 456 789', location: 'Phnom Penh, St. 128', address: 'Phnom Penh, St. 128', status: 'Active', totalDebt: 0, createdAt: daysAgo(190) },
  { id: 'sup3', code: 'SUP-0003', name: 'Tonle Consumer Goods', phone: '086 111 222', location: 'Siem Reap, National Rd 6', address: 'Siem Reap, National Rd 6', status: 'Active', totalDebt: 640, createdAt: daysAgo(150) },
  { id: 'sup4', code: 'SUP-0004', name: 'Bassac Foods Import', phone: '011 999 888', location: 'Phnom Penh, Chbar Ampov', address: 'Phnom Penh, Chbar Ampov', status: 'Inactive', totalDebt: 0, createdAt: daysAgo(140) },
]

export const customers: AppRecord[] = [
  { id: 'cus0', code: 'CUS-0000', name: 'Walk-in Customer', phone: '', location: '', address: '', status: 'Active', debtBalance: 0, is_walk_in: true, createdAt: daysAgo(200) },
  { id: 'cus1', code: 'CUS-0001', name: 'Nita Sok', phone: '012 777 001', location: 'Phnom Penh, Toul Kork', address: 'Phnom Penh, Toul Kork', status: 'Active', debtBalance: 246, createdAt: daysAgo(180) },
  { id: 'cus2', code: 'CUS-0002', name: 'Ratana Pich', phone: '012 777 002', location: 'Phnom Penh, Chamkarmon', address: 'Phnom Penh, Chamkarmon', status: 'Active', debtBalance: 0, createdAt: daysAgo(178) },
  { id: 'cus3', code: 'CUS-0003', name: 'Vuthy Long', phone: '012 777 003', location: 'Kandal, Ta Khmau', address: 'Kandal, Ta Khmau', status: 'Active', debtBalance: 125, createdAt: daysAgo(150) },
  { id: 'cus4', code: 'CUS-0004', name: 'Sopheak Nguon', phone: '012 777 004', location: 'Phnom Penh, Sen Sok', address: 'Phnom Penh, Sen Sok', status: 'Active', debtBalance: 0, createdAt: daysAgo(120) },
  { id: 'cus5', code: 'CUS-0005', name: 'Bopha Chen', phone: '012 777 005', location: 'Phnom Penh, Russey Keo', address: 'Phnom Penh, Russey Keo', status: 'Active', debtBalance: 68.5, createdAt: daysAgo(90) },
  { id: 'cus6', code: 'CUS-0006', name: 'Chanlina Tep', phone: '012 777 006', location: 'Phnom Penh, Dangkor', address: 'Phnom Penh, Dangkor', status: 'Inactive', debtBalance: 0, createdAt: daysAgo(70) },
]

type ProductSeed = {
  name: string
  categoryId: string
  cost: number
  price: number
  qty: number
  brandId?: string
}

const productSeeds: ProductSeed[] = [
  { name: 'Coca-Cola 350ml', categoryId: 'cat1', cost: 0.5, price: 0.8, qty: 240, brandId: 'br1' },
  { name: 'Sprite 350ml', categoryId: 'cat1', cost: 0.5, price: 0.8, qty: 180, brandId: 'br1' },
  { name: 'Water 1.5L', categoryId: 'cat1', cost: 0.3, price: 0.6, qty: 500 },
  { name: 'Energy Drink 250ml', categoryId: 'cat1', cost: 0.9, price: 1.5, qty: 96 },
  { name: 'Instant Noodles 60g', categoryId: 'cat2', cost: 0.45, price: 0.75, qty: 320, brandId: 'br2' },
  { name: 'Salted Chips 90g', categoryId: 'cat2', cost: 0.7, price: 1.2, qty: 140 },
  { name: 'Butter Cookies 200g', categoryId: 'cat2', cost: 1.1, price: 1.8, qty: 60 },
  { name: 'Dish Soap 500ml', categoryId: 'cat3', cost: 1.2, price: 2.0, qty: 80, brandId: 'br3' },
  { name: 'Laundry Powder 1kg', categoryId: 'cat3', cost: 2.4, price: 3.5, qty: 55 },
  { name: 'Trash Bags 20pcs', categoryId: 'cat3', cost: 0.9, price: 1.4, qty: 110 },
  { name: 'Soap Bar 120g', categoryId: 'cat4', cost: 0.55, price: 0.95, qty: 200, brandId: 'br4' },
  { name: 'Shampoo 400ml', categoryId: 'cat4', cost: 1.8, price: 2.9, qty: 72 },
  { name: 'Toothpaste 150g', categoryId: 'cat4', cost: 1.0, price: 1.7, qty: 130 },
  { name: 'Fresh Milk 1L', categoryId: 'cat5', cost: 1.3, price: 1.9, qty: 40, brandId: 'br5' },
  { name: 'Yogurt Cup 100g', categoryId: 'cat5', cost: 0.5, price: 0.9, qty: 8 },
  { name: 'Cheese Slices 10pcs', categoryId: 'cat5', cost: 1.5, price: 2.4, qty: 25 },
  { name: 'Ballpoint Pen', categoryId: 'cat6', cost: 0.2, price: 0.4, qty: 400, brandId: 'br6' },
]

export const products: AppRecord[] = productSeeds.map((seed, i) => {
  const category = categories.find(item => item.id === seed.categoryId)!
  const brand = seed.brandId ? brandById(seed.brandId) : undefined
  const id = `prd${i + 1}`
  return {
    id,
    code: `PRD-${String(i + 1).padStart(4, '0')}`,
    name: seed.name,
    categoryId: seed.categoryId,
    category: category.name,
    brandId: brand?.id ?? null,
    brand: brand?.name ?? '',
    supplierId: `sup${(i % 3) + 1}`,
    supplier: suppliers[i % 3]!.name,
    costPrice: seed.cost,
    salePrice: seed.price,
    quantity: seed.qty,
    // Most products have an image; leave a few null so the placeholder path stays verifiable.
    imageUrl: i % 8 === 7 ? null : `https://picsum.photos/seed/${id}/480/360`,
    status: seed.qty <= 10 ? 'Low Stock' : 'Active',
    createdAt: daysAgo(85 - i),
  }
})

export const productName = (id: string) => String(products.find(p => p.id === id)?.name || 'Unknown product')
export const productById = (id: string) => products.find(p => p.id === id)

/* ------------------------------------------------------------------ */
/* Transactions                                                        */
/* ------------------------------------------------------------------ */

const PAYMENT_METHODS = ['Cash', 'Card', 'Mobile Payment'] as const

function saleItems(seedIndex: number, lineCount: number): AppRecord[] {
  return Array.from({ length: lineCount }, (_, i) => {
    const product = pick(products, seedIndex + i * 3)
    const quantity = ((seedIndex + i) % 4) + 1
    const price = Number(product.salePrice ?? 0)
    return {
      id: createId('line'),
      productId: String(product.id),
      name: String(product.name),
      quantity,
      price,
      discountPercent: 0,
      total: Math.round(price * quantity * 100) / 100,
    }
  })
}

function buildSales(): AppRecord[] {
  const rows: AppRecord[] = []
  let counter = 1001
  for (let day = 29; day >= 0; day -= 1) {
    const salesPerDay = day % 4 === 0 ? 1 : day % 3 === 0 ? 2 : 3
    for (let s = 0; s < salesPerDay; s += 1) {
      const seedIndex = day * 3 + s
      const items = saleItems(seedIndex, ((seedIndex % 3) + 1) + 1)
      const subtotal = Math.round(items.reduce((sum, item) => sum + Number(item.total), 0) * 100) / 100
      const discount = seedIndex % 7 === 0 ? Math.round(subtotal * 0.05 * 100) / 100 : 0
      const total = Math.round((subtotal - discount) * 100) / 100
      const customer = pick(customers, seedIndex)
      const onCredit = seedIndex % 6 === 0 && customer.status === 'Active'
      const paidAmount = onCredit ? Math.round(total * 0.5 * 100) / 100 : total
      const status = paidAmount >= total ? 'Paid' : paidAmount > 0 ? 'Partial' : 'Unpaid'
      rows.push({
        id: `sale${counter - 1000}`,
        saleNo: `SALE-${String(counter).padStart(5, '0')}`,
        createdAt: daysAgo(day),
        date: dateOnly(day),
        customerId: customer.id,
        customer: customer.name,
        items,
        lineCount: items.length,
        subtotal,
        discount,
        total,
        paidAmount,
        remaining: Math.round((total - paidAmount) * 100) / 100,
        paymentMethod: onCredit ? 'Credit' : pick(PAYMENT_METHODS, seedIndex),
        cashier: pick(['Sokha Chan', 'Dara Kim'], seedIndex),
        status,
      })
      counter += 1
    }
  }
  return rows
}

export const sales: AppRecord[] = buildSales()

/** Customer-return history rows (sale_returns documents, spec SRT-…). */
export const saleReturns: AppRecord[] = sales.slice(0, 4).map((sale, i) => {
  const items = (sale.items as AppRecord[]).slice(0, 1)
  const refund = Math.round(items.reduce((sum, item) => sum + Number(item.total), 0) * 0.5 * 100) / 100
  return {
    id: `srt${i + 1}`,
    returnNo: `SRT-${String(13 - i).padStart(6, '0')}`,
    saleId: String(sale.id),
    saleNo: String(sale.saleNo),
    createdAt: daysAgo(i * 4 + 1),
    date: dateOnly(i * 4 + 1),
    customer: String(sale.customer || ''),
    itemCount: items.length,
    refundAmount: refund,
    restockedQuantity: i % 2 === 0 ? 1 : 0,
    reason: pick(['Wrong item ordered', 'Damaged on delivery', 'Customer changed mind', 'Expired product'], i),
    user: String(sale.cashier || '—'),
  }
})

export const stockIns: AppRecord[] = Array.from({ length: 14 }, (_, i) => {
  const supplier = suppliers[i % 3]!
  const items: AppRecord[] = saleItems(i * 5 + 2, ((i % 2) + 1) + 1).map((item) => {
    const product = productById(String(item.productId))
    // Purchase volume looks real: roughly half the product's stock level per
    // document, so 30 days of POS sales never drive the balance negative.
    const baseQty = Math.max(40, Math.ceil(Number(product?.quantity ?? 0) * 0.5))
    return {
      ...item,
      // Purchases are costed at the product cost price.
      price: Number(product?.costPrice ?? item.price),
      quantity: baseQty,
    }
  })
  const total = Math.round(items.reduce((sum, item) => sum + Number(item.price) * Number(item.quantity), 0) * 100) / 100
  const unpaid = i % 4 === 1
  const paidAmount = unpaid ? Math.round(total * 0.4 * 100) / 100 : total
  return {
    id: `sin${i + 1}`,
    purchaseNo: `PIN-${String(80 + i).padStart(5, '0')}`,
    createdAt: daysAgo(28 - i * 2),
    date: dateOnly(28 - i * 2),
    supplierId: supplier.id,
    supplier: supplier.name,
    items,
    lineCount: items.length,
    total,
    paidAmount,
    remaining: Math.round((total - paidAmount) * 100) / 100,
    status: unpaid ? 'Partial' : 'Completed',
    user: pick(['Sokha Chan', 'Dara Kim'], i),
  }
})

/** Supplier-return history rows (purchase_returns documents, spec PRT-…). */
export const purchaseReturns: AppRecord[] = stockIns.slice(0, 3).map((purchase, i) => {
  const items = (purchase.items as AppRecord[]).slice(0, 1)
  const refund = Math.round(items.reduce((sum, item) => sum + Number(item.price) * 1, 0) * 100) / 100
  return {
    id: `prt${i + 1}`,
    returnNo: `PRT-${String(16 - i).padStart(6, '0')}`,
    stockInId: String(purchase.id),
    purchaseNo: String(purchase.purchaseNo),
    createdAt: daysAgo(i * 5 + 2),
    date: dateOnly(i * 5 + 2),
    supplier: String(purchase.supplier || ''),
    itemCount: items.length,
    refundAmount: refund,
    reason: pick(['Damaged in transit', 'Wrong specification', 'Unsellable stock'], i),
    user: String(purchase.user || '—'),
  }
})

/**
 * Immutable movement ledger (spec: every stock change creates one movement
 * row). Built chronologically so per-product running balances stay
 * deterministic; sales, damage, returns and adjustments move the aggregate.
 */
function buildStockMovements(): AppRecord[] {
  const movementRow = (row: Omit<AppRecord, 'id'>): AppRecord => ({ id: createId('mv'), ...row })

  const baseRow = (productId: string, date: string, createdAt: string) => {
    const product = productById(productId)
    return {
      createdAt,
      date,
      productId,
      product: String(product?.name ?? ''),
    }
  }

  // 1) Stock In (chronological, oldest first).
  const rows: AppRecord[] = []
  for (const purchase of stockIns) {
    (purchase.items as AppRecord[]).forEach((item) => {
      rows.push(movementRow({
        ...baseRow(String(item.productId), String(purchase.date), String(purchase.createdAt)),
        type: 'Stock In',
        quantity: Number(item.quantity),
        unitPrice: Number(item.price ?? 0),
        reference: String(purchase.purchaseNo),
        documentNo: String(purchase.purchaseNo),
        user: String(purchase.user || '—'),
        note: '',
      }))
    })
  }

  // 2) Sales — aggregate movements.
  for (const sale of sales) {
    for (const item of (sale.items as AppRecord[])) {
      const baseQty = Math.round(Number(item.quantity) * 100) / 100
      const unitPriceBase = Math.round(Number(item.price ?? 0) * 100) / 100
      rows.push(movementRow({
        ...baseRow(String(item.productId), String(sale.date), String(sale.createdAt)),
        type: 'Sale',
        quantity: -baseQty,
        unitPrice: unitPriceBase,
        reference: String(sale.saleNo),
        documentNo: String(sale.saleNo),
        user: String(sale.cashier || '—'),
        note: 'POS sale',
      }))
    }
  }

  // 3) Damage / adjustments.
  const stockOps: Array<{ productId: string, type: 'Damage' | 'Adjustment', qty: number, reference: string, user: string, note: string, daysAgo: number }> = [
    { productId: 'prd15', type: 'Damage', qty: 6, reference: 'ADJ-00015', user: 'Dara Kim', note: 'Broken during transport', daysAgo: 2 },
    { productId: 'prd4', type: 'Damage', qty: 5, reference: 'ADJ-00016', user: 'Dara Kim', note: 'Dented cans removed', daysAgo: 7 },
    { productId: 'prd1', type: 'Adjustment', qty: 4, reference: 'ADJ-00013', user: 'Dara Kim', note: 'Stock count correction', daysAgo: 9 },
    { productId: 'prd2', type: 'Adjustment', qty: -3, reference: 'ADJ-00012', user: 'Sokha Chan', note: 'Stock count correction', daysAgo: 11 },
  ]
  for (const op of stockOps) {
    const product = productById(op.productId)!
    const when = daysAgo(op.daysAgo)
    const signed = op.type === 'Adjustment' ? op.qty : -op.qty
    const label = op.type === 'Adjustment'
      ? (signed >= 0 ? 'Adjustment Increase' : 'Adjustment Decrease')
      : op.type
    rows.push(movementRow({
      ...baseRow(op.productId, dateOnly(op.daysAgo), when),
      type: label,
      quantity: signed,
      unitPrice: Number(product.costPrice ?? 0),
      reference: op.reference,
      documentNo: op.reference,
      user: op.user,
      note: op.note,
    }))
  }
  for (const ret of saleReturns) {
    if (Number(ret.restockedQuantity) <= 0) continue
    const sale = sales.find(row => String(row.id) === String(ret.saleId))
    const item = ((sale?.items as AppRecord[] | undefined) ?? [])[0]
    if (!item) continue
    rows.push(movementRow({
      ...baseRow(String(item.productId), String(ret.date), String(ret.createdAt)),
      type: 'Sale Return',
      quantity: Number(ret.restockedQuantity),
      unitPrice: Number(item.price ?? 0),
      reference: String(ret.returnNo),
      documentNo: String(ret.returnNo),
      user: String(ret.user || '—'),
      note: 'Customer return restocked',
    }))
  }
  for (const ret of purchaseReturns) {
    const purchase = stockIns.find(row => String(row.id) === String(ret.stockInId))
    const item = ((purchase?.items as AppRecord[] | undefined) ?? [])[0]
    if (!item) continue
    rows.push(movementRow({
      ...baseRow(String(item.productId), String(ret.date), String(ret.createdAt)),
      type: 'Purchase Return',
      quantity: -1,
      unitPrice: Number(item.price ?? 0),
      reference: String(ret.returnNo),
      documentNo: String(ret.returnNo),
      user: String(ret.user || '—'),
      note: 'Returned to supplier',
    }))
  }

  // 5) Running balances per product.
  const chronological = [...rows].sort((a, b) => String(a.createdAt).localeCompare(String(b.createdAt)))
  const balanceByProduct = new Map<string, number>()
  for (const row of chronological) {
    const pid = String(row.productId)
    const before = balanceByProduct.get(pid) ?? 0
    const qty = Number(row.quantity ?? 0)
    row.qtyIn = qty > 0 ? qty : 0
    row.qtyOut = qty < 0 ? Math.abs(qty) : 0
    row.balanceBefore = before
    row.balanceAfter = before + qty
    balanceByProduct.set(pid, before + qty)
  }

  return chronological
    .slice()
    .sort((a, b) => String(b.createdAt).localeCompare(String(a.createdAt)))
}

export const stockMovements: AppRecord[] = buildStockMovements()

export const customerDebtPayments: AppRecord[] = [
  { id: 'cdp1', createdAt: daysAgo(1), date: dateOnly(1), customerId: 'cus1', customer: 'Nita Sok', amount: 120, paymentMethod: 'Cash', reference: 'PAY-00310', user: 'Dara Kim' },
  { id: 'cdp2', createdAt: daysAgo(4), date: dateOnly(4), customerId: 'cus3', customer: 'Vuthy Long', amount: 75, paymentMethod: 'Mobile Payment', reference: 'PAY-00309', user: 'Dara Kim' },
  { id: 'cdp3', createdAt: daysAgo(8), date: dateOnly(8), customerId: 'cus5', customer: 'Bopha Chen', amount: 30, paymentMethod: 'Cash', reference: 'PAY-00308', user: 'Sokha Chan' },
]

export const supplierDebtPayments: AppRecord[] = [
  { id: 'sdp1', createdAt: daysAgo(2), date: dateOnly(2), supplierId: 'sup3', supplier: 'Tonle Consumer Goods', amount: 360, paymentMethod: 'Bank Transfer', reference: 'PAY-00311', user: 'Sokha Chan' },
  { id: 'sdp2', createdAt: daysAgo(6), date: dateOnly(6), supplierId: 'sup1', supplier: 'Angkor Wholesale Co.', amount: 900, paymentMethod: 'Bank Transfer', reference: 'PAY-00307', user: 'Sokha Chan' },
]

/* ------------------------------------------------------------------ */
/* Invoice/document-level debt rows (spec §2.1.10 debt reports).       */
/* One row per customer debt invoice / supplier purchase debt document.*/
/* ------------------------------------------------------------------ */

const DEBT_TERM_DAYS = 30

function plusDays(day: string, days: number) {
  const d = new Date(`${day}T00:00:00Z`)
  d.setUTCDate(d.getUTCDate() + days)
  return d.toISOString().slice(0, 10)
}

function debtStatus(total: unknown, paid: unknown) {
  const remaining = Math.round((Number(total || 0) - Number(paid || 0)) * 100) / 100
  if (remaining <= 0) return 'PAID'
  return Number(paid || 0) > 0 ? 'PARTIAL' : 'UNPAID'
}

function buildCustomerDebts(): AppRecord[] {
  return sales
    .filter(sale => Number(sale.remaining) > 0 || sale.paymentMethod === 'Credit')
    .map((sale, index) => ({
      id: `cdebt${index + 1}`,
      createdAt: String(sale.createdAt),
      saleId: String(sale.id),
      customerId: String(sale.customerId),
      customer: String(sale.customer || 'Walk-in customer'),
      invoiceNo: String(sale.invoiceNo || sale.saleNo),
      date: String(sale.date),
      invoiceTotal: Number(sale.total),
      paidAmount: Number(sale.paidAmount),
      remainingAmount: Number(sale.remaining),
      dueDate: plusDays(String(sale.date), DEBT_TERM_DAYS),
      status: debtStatus(sale.total, sale.paidAmount),
    }))
    .sort((a, b) => String(b.date).localeCompare(String(a.date)))
}

function buildSupplierDebts(): AppRecord[] {
  return stockIns
    .filter(row => Number(row.remaining) > 0)
    .map((row, index) => ({
      id: `sdebt${index + 1}`,
      createdAt: String(row.createdAt),
      stockTransactionId: String(row.id),
      supplierId: String(row.supplierId),
      supplier: String(row.supplier || '—'),
      purchaseNo: String(row.purchaseNo),
      date: String(row.date),
      totalAmount: Number(row.total),
      paidAmount: Number(row.paidAmount),
      remainingAmount: Number(row.remaining),
      dueDate: plusDays(String(row.date), DEBT_TERM_DAYS),
      status: debtStatus(row.total, row.paidAmount),
    }))
    .sort((a, b) => String(b.date).localeCompare(String(a.date)))
}

export const customerDebts: AppRecord[] = buildCustomerDebts()
export const supplierDebts: AppRecord[] = buildSupplierDebts()

export const expenses: AppRecord[] = [
  { id: 'exp1', createdAt: daysAgo(1), date: dateOnly(1), category: 'Utilities', description: 'Electricity bill', amount: 85, paymentMethod: 'Cash', user: 'Sokha Chan' },
  { id: 'exp2', createdAt: daysAgo(3), date: dateOnly(3), category: 'Rent', description: 'Shop rent (weekly)', amount: 150, paymentMethod: 'Bank Transfer', user: 'Sokha Chan' },
  { id: 'exp3', createdAt: daysAgo(5), date: dateOnly(5), category: 'Salaries', description: 'Staff weekly pay', amount: 350, paymentMethod: 'Cash', user: 'Sokha Chan' },
  { id: 'exp4', createdAt: daysAgo(9), date: dateOnly(9), category: 'Supplies', description: 'POS paper rolls', amount: 18, paymentMethod: 'Cash', user: 'Dara Kim' },
  { id: 'exp5', createdAt: daysAgo(12), date: dateOnly(12), category: 'Utilities', description: 'Water bill', amount: 12.5, paymentMethod: 'Cash', user: 'Dara Kim' },
  { id: 'exp6', createdAt: daysAgo(15), date: dateOnly(15), category: 'Rent', description: 'Shop rent (weekly)', amount: 150, paymentMethod: 'Bank Transfer', user: 'Sokha Chan' },
  { id: 'exp7', createdAt: daysAgo(19), date: dateOnly(19), category: 'Transport', description: 'Delivery motorbike fuel', amount: 22, paymentMethod: 'Cash', user: 'Dara Kim' },
  { id: 'exp8', createdAt: daysAgo(23), date: dateOnly(23), category: 'Salaries', description: 'Staff weekly pay', amount: 350, paymentMethod: 'Cash', user: 'Sokha Chan' },
]
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiEndpoints } from '../app/utils/constants/api-endpoints'
import { createHttpEntityRepository, createHttpPosCommandRepository } from '../app/repositories/http/entities'

interface CapturedRequest {
  method: string
  url: string
  query?: Record<string, unknown>
  body?: unknown
  options?: Record<string, unknown>
}

function withFakeApi(handler: (request: CapturedRequest) => unknown) {
  const captured: CapturedRequest[] = []
  const fakeApi = () => ({
    get: async (url: string, options?: { query?: Record<string, unknown> }) => {
      captured.push({ method: 'GET', url, query: options?.query })
      return handler(captured[captured.length - 1]!)
    },
    post: async (url: string, body?: unknown) => {
      captured.push({ method: 'POST', url, body })
      return handler(captured[captured.length - 1]!)
    },
    put: async (url: string, body?: unknown) => {
      captured.push({ method: 'PUT', url, body })
      return handler(captured[captured.length - 1]!)
    },
    patch: async (url: string, body?: unknown) => {
      captured.push({ method: 'PATCH', url, body })
      return handler(captured[captured.length - 1]!)
    },
    delete: async (url: string, options?: Record<string, unknown>) => {
      captured.push({ method: 'DELETE', url, options })
      return handler(captured[captured.length - 1]!)
    },
  })
  vi.stubGlobal('useApi', fakeApi)
  return captured
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('purchase draft lifecycle commands (docs/04)', () => {
  it('saves a draft to POST /stock/in/drafts with header + lines only', async () => {
    const captured = withFakeApi(() => ({ data: { id: 'draft-1', status: 'DRAFT' } }))
    const commands = createHttpPosCommandRepository()
    const record = await commands.createPurchaseDraft({
      lines: [{ productId: 'prd-1', quantity: 5, unitCost: 2 }],
      supplierId: 'sup-1',
      paidAmount: 4,
      paymentMethod: 'Cash',
      taxAmount: 1,
      currency: 'USD',
      exchangeRate: 1,
      note: 'morning order',
      idempotencyKey: 'retry-key-1',
    })
    expect(captured[0]?.method).toBe('POST')
    expect(captured[0]?.url).toBe(ApiEndpoints.STOCK_IN_DRAFTS)
    expect(captured[0]?.body).toMatchObject({
      supplier_id: 'sup-1',
      paid_amount: 4,
      payment_method: 'CASH',
      tax_amount: 1,
      currency: 'USD',
      exchange_rate: 1,
      note: 'morning order',
      idempotency_key: 'retry-key-1',
      items: [{ product_id: 'prd-1', quantity: 5, unit_cost: 2 }],
    })
    expect(record).toMatchObject({ id: 'draft-1', status: 'DRAFT' })
  })

  it('edits a draft in place on PATCH /stock/in/{id}/draft', async () => {
    const captured = withFakeApi(() => ({ data: { id: 'draft-1', status: 'DRAFT' } }))
    const commands = createHttpPosCommandRepository()
    await commands.updatePurchaseDraft({
      draftId: 'draft-1',
      lines: [{ productId: 'prd-2', quantity: 3, unitCost: 2 }],
      supplierId: 'sup-1',
      paidAmount: 6,
      paymentMethod: 'Bank Transfer',
    })
    expect(captured[0]?.method).toBe('PATCH')
    expect(captured[0]?.url).toBe(ApiEndpoints.STOCK_IN_DRAFT('draft-1'))
    expect(captured[0]?.body).toMatchObject({
      supplier_id: 'sup-1',
      paid_amount: 6,
      payment_method: 'BANK_QR',
      items: [{ product_id: 'prd-2', quantity: 3, unit_cost: 2 }],
    })
  })

  it('confirms once via POST /stock/in/{id}/confirm and cancels with a reason', async () => {
    const captured = withFakeApi(() => ({ data: { id: 'draft-1', status: 'CONFIRMED' } }))
    const commands = createHttpPosCommandRepository()

    await commands.confirmPurchaseDraft({
      draftId: 'draft-1',
      paidAmount: 4,
      paymentMethod: 'Cash',
      currency: 'USD',
      exchangeRate: 1,
    })
    expect(captured[0]?.method).toBe('POST')
    expect(captured[0]?.url).toBe(ApiEndpoints.STOCK_IN_CONFIRM('draft-1'))
    expect(captured[0]?.body).toMatchObject({ paid_amount: 4, payment_method: 'CASH' })

    await commands.cancelPurchaseDraft({ draftId: 'draft-1', reason: 'ordered too much' })
    expect(captured[1]?.method).toBe('POST')
    expect(captured[1]?.url).toBe(ApiEndpoints.STOCK_IN_CANCEL('draft-1'))
    expect(captured[1]?.body).toMatchObject({ reason: 'ordered too much' })
  })
})

describe('cross-currency tender commands (docs/05)', () => {
  it('records the tender currency and cash handed over on purchases', async () => {
    const captured = withFakeApi(() => ({ data: { id: 'sti-9' } }))
    const commands = createHttpPosCommandRepository()
    await commands.createPurchase({
      lines: [{ productId: 'prd-1', quantity: 5, unitCost: 2 }],
      supplierId: 'sup-1',
      paymentCurrency: 'KHR',
      tenderedAmount: 40000,
      exchangeRate: 4000,
    })
    expect(captured[0]?.body).toMatchObject({
      payment_currency: 'KHR',
      tendered_amount: 40000,
      exchange_rate: 4000,
    })
  })

  it('records the tender snapshot on customer and supplier debt payments', async () => {
    const captured = withFakeApi(() => ({ data: { id: 'pay-1' } }))
    const commands = createHttpPosCommandRepository()
    await commands.payCustomerDebt({
      customerId: 'cus-1',
      debtId: 'debt-1',
      amount: 20000,
      paymentMethod: 'BANK_QR',
      paymentCurrency: 'USD',
      exchangeRate: 4000,
      tenderedAmount: 5,
    })
    expect(captured[0]?.body).toMatchObject({
      amount: 20000,
      payment_currency: 'USD',
      exchange_rate: 4000,
      tendered_amount: 5,
    })
  })
})

describe('payment reversal command (docs/05)', () => {
  it('posts the mandatory reason to POST /pos/payments/{id}/reverse', async () => {
    const captured = withFakeApi(() => ({ data: { id: 'rev-1', amount: -5 } }))
    const commands = createHttpPosCommandRepository()
    const record = await commands.reversePayment({ paymentId: 'pay-7', reason: 'wrong invoice' })
    expect(captured[0]?.method).toBe('POST')
    expect(captured[0]?.url).toBe(ApiEndpoints.PAYMENT_REVERSE('pay-7'))
    expect(captured[0]?.body).toMatchObject({ reason: 'wrong invoice' })
    expect(record).toMatchObject({ id: 'rev-1', amount: -5 })
  })
})

describe('payments ledger adaptation (Finance → Payments)', () => {
  it('maps the tender snapshot and reversal evidence onto camelCase rows', async () => {
    const captured = withFakeApi(() => ({
      data: [
        {
          id: 'pay-1',
          payment_no: 'CDP-000012',
          payment_date: '2026-11-22T03:00:00Z',
          payment_type: 'CUSTOMER_DEBT_PAYMENT',
          payment_method: 'CASH',
          amount: '20000.00',
          currency: 'KHR',
          document_currency: 'KHR',
          tendered_currency: 'USD',
          tendered_amount: '5.00',
          exchange_rate: '4000.000000',
          reference_no: null,
          customer_name: 'Sok',
          supplier_name: null,
          sale_invoice_no: 'INV-000009',
          note: null,
          user_name: 'admin',
        },
        {
          id: 'pay-2',
          payment_no: 'CDP-000011',
          payment_date: '2026-11-21T03:00:00Z',
          payment_type: 'SALE_PAYMENT',
          payment_method: 'CASH',
          amount: '-5.00',
          currency: 'USD',
          document_currency: 'USD',
          tendered_currency: 'USD',
          tendered_amount: '-5.00',
          exchange_rate: '1',
          reversal_of_id: 'pay-9',
          reversed_at: '2026-11-21T04:00:00Z',
          reversal_reason: 'wrong invoice',
          reference_no: null,
          customer_name: 'Sok',
          supplier_name: null,
          sale_invoice_no: 'INV-000008',
          note: 'Reversal of CDP-000010: wrong invoice',
          user_name: 'admin',
        },
      ],
      meta: { page: 1, limit: 100, total: 2, totalPages: 1 },
    }))
    const repository = createHttpEntityRepository()
    const { items } = await repository.list('payments', {})

    expect(captured[0]?.url).toBe(ApiEndpoints.REPORT_PAYMENTS)
    expect(items[0]).toMatchObject({
      amount: 20000,
      currency: 'KHR',
      tenderedCurrency: 'USD',
      tenderedAmount: 5,
      tenderedLabel: '5 USD',
      reversalOfId: null,
    })
    // The reversed original keeps its amount; the compensating row is negative
    // and carries the reason.
    expect(items[1]).toMatchObject({
      amount: -5,
      reversalOfId: 'pay-9',
      reversalReason: 'wrong invoice',
    })
    expect(String(items[1]?.reversedAt || '')).toContain('2026-11-21')
  })
})

describe('purchase report draft visibility (docs/04)', () => {
  it('shows DRAFT/CANCELLED document status instead of a derived payment status', async () => {
    const captured = withFakeApi(() => ({
      data: [
        {
          transaction_id: 'tx-1',
          stock_transaction_item_id: 'txi-1',
          product_id: 'prd-1',
          document_no: 'DRAFT-AB12CD34',
          transaction_date: '2026-11-22',
          supplier_name: 'Sok Supplies',
          product_name: 'Banner',
          quantity: 5,
          returned_quantity: 0,
          unit_cost: 2,
          total_cost: 10,
          status: 'DRAFT',
          document_status: 'DRAFT',
          currency: 'USD',
          exchange_rate: 1,
        },
        {
          transaction_id: 'tx-2',
          stock_transaction_item_id: 'txi-2',
          product_id: 'prd-2',
          document_no: 'STI-000004',
          transaction_date: '2026-11-21',
          supplier_name: 'Sok Supplies',
          product_name: 'Poster',
          quantity: 2,
          returned_quantity: 0,
          unit_cost: 2,
          total_cost: 4,
          status: 'CONFIRMED',
          document_status: 'CONFIRMED',
          currency: 'USD',
          exchange_rate: 1,
        },
      ],
      meta: { page: 1, limit: 500, total: 2, totalPages: 1 },
    }))
    const repository = createHttpEntityRepository()
    const { items } = await repository.list('stockIns', {})

    expect(captured[0]?.url).toBe(ApiEndpoints.REPORT_PURCHASES)
    const drafts = items.filter(row => String(row.id) === 'tx-1')
    expect(drafts).toHaveLength(1)
    expect(drafts[0]).toMatchObject({
      status: 'DRAFT',
      documentStatus: 'DRAFT',
      // A draft posts nothing: never "paid" on paper.
      paidAmount: 0,
      remaining: 0,
    })
    // A confirmed document keeps the derived Completed/Partial status.
    const confirmed = items.filter(row => String(row.id) === 'tx-2')
    expect(confirmed[0]).toMatchObject({ status: 'Completed', documentStatus: 'CONFIRMED' })
  })
})

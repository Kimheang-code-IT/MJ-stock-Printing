import { describe, expect, it } from 'vitest'
import { normalizePartyHistory, partyDay, partyHistoryInPeriod } from '../app/utils/party/ledger'

describe('party history normalizer', () => {
  it('exports only rows inside the inclusive chosen period, including the end day', () => {
    const dates = ['2026-10-31T23:59:59Z', '2026-11-01T00:00:00Z', '2026-11-28T23:59:59Z', '2026-11-29T00:00:00Z', null]
    expect(dates.filter(date => partyHistoryInPeriod(date, '2026-11-01', '2026-11-28'))).toEqual(dates.slice(1, 3))
    expect(partyHistoryInPeriod(null, '', '')).toBe(true)
    expect(partyHistoryInPeriod('2026-11-28', '', '2026-11-28')).toBe(true)
    expect(partyHistoryInPeriod('2026-11-28', '2026-11-28', '')).toBe(true)
    expect(partyHistoryInPeriod('2026-11-28', '2026-11-29', '2026-11-01')).toBe(false)
  })
  it('maps a customer sale-history row', () => {
    const row = normalizePartyHistory('customer', {
      id: 's1',
      invoice_no: 'INV-1',
      sale_date: '2026-01-01T09:00:00Z',
      grand_total: '100.00',
      paid_amount: '60.00',
      debt_amount: '40.00',
      payment_status: 'PARTIAL',
      sale_status: 'COMPLETED',
    })
    expect(row).toEqual({
      id: 's1',
      documentNo: 'INV-1',
      date: '2026-01-01T09:00:00Z',
      total: 100,
      currency: 'USD',
      paidAmount: 60,
      debtAmount: 40,
      status: 'PARTIAL',
      returnable: true,
    })
  })

  it('maps a supplier purchase-history row', () => {
    const row = normalizePartyHistory('supplier', {
      id: 't1',
      document_no: 'PIN-1',
      transaction_date: '2026-02-02T00:00:00Z',
      total: '250.00',
      status: 'CONFIRMED',
    })
    expect(row.documentNo).toBe('PIN-1')
    expect(row.total).toBe(250)
    expect(row.status).toBe('CONFIRMED')
    expect(row.returnable).toBe(true)
  })

  it('marks fully returned documents as not returnable', () => {
    const sale = normalizePartyHistory('customer', {
      id: 's2',
      invoice_no: 'INV-2',
      sale_status: 'RETURNED',
      payment_status: 'PAID',
    })
    expect(sale.returnable).toBe(false)

    const purchase = normalizePartyHistory('supplier', {
      id: 't2',
      document_no: 'PIN-2',
      status: 'CANCELLED',
    })
    expect(purchase.returnable).toBe(false)
  })

  it('exposes an inclusive YYYY-MM-DD day bucket', () => {
    expect(partyDay('2026-02-02T23:59:59Z')).toBe('2026-02-02')
    expect(partyDay('')).toBe('')
  })
})

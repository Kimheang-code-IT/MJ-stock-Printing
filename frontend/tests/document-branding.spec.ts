import { describe, expect, it } from 'vitest'
import { LETTERHEAD_ADDRESS, LETTERHEAD_PHONE, DOCUMENT_NOTES } from '../app/utils/print/brand'
import { buildLetterheadHtml } from '../app/utils/print/letterhead'
import { buildSaleInvoiceHtml } from '../app/utils/print/invoice'
import { buildPurchaseDocumentHtml } from '../app/utils/print/purchase'

describe('owner-approved static print wording', () => {
  it('prints the fixed bilingual address and four phone numbers instead of editable contacts', () => {
    const html = buildLetterheadHtml({ businessName: 'Configured title', logoUrl: '/logo.png',
      businessAddress: 'Old address', businessPhone: 'Old phone' })
    expect(html).toContain('Configured title')
    expect(html).toContain(LETTERHEAD_ADDRESS)
    expect(html).toContain(LETTERHEAD_PHONE)
    expect(html).not.toContain('Old address')
    expect(html).not.toContain('Old phone')
    expect(LETTERHEAD_ADDRESS).toContain('Address: #168, Street 11, New World Borey, National Road No. 03, Project 01, Phnom Penh')
    expect(LETTERHEAD_PHONE).toBe('Telephone No.: +855 081 99 25 15 / 096 20 21 233 / 068 99 25 15 / 099 99 25 15')
  })

  it('prints the five exact terms only on sales invoices', () => {
    const sale = buildSaleInvoiceHtml({ shopName: 'MJ', invoiceNo: 'INV-NOTE', dateLabel: '2026-11-28',
      customerName: 'Customer', cashier: 'Admin', currency: 'USD', lines: [],
      previousDebtAmount: 0, depositAmount: 0, outstandingAmount: 0 })
    const purchase = buildPurchaseDocumentHtml({ shopName: 'MJ', purchaseNo: 'STI-NOTE', dateLabel: '2026-11-28',
      supplier: 'Supplier', currency: 'USD', lines: [] })
    expect(DOCUMENT_NOTES).toHaveLength(5)
    expect(sale).toContain('ចំណាំ / Note')
    expect(purchase).not.toContain('ចំណាំ / Note')
    for (const note of DOCUMENT_NOTES) {
      expect(sale.split(note)).toHaveLength(2)
      expect(purchase).not.toContain(note)
    }
    expect(DOCUMENT_NOTES[0]).toBe('សម្រាប់អតិថិជន តាមបណ្តាលខេត្ត/ក្រុង សុំធ្វើទូទាត់ជាមុន ទើបធ្វើជូន។')
    expect(DOCUMENT_NOTES[4]).toBe('អតិថិជនបញ្ជាក់ (ខ្នាត ទំហំ ចំនួន) អោយបានត្រូវ។')
  })
})

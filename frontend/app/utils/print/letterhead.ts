import { absoluteAssetUrl, escapeHtml } from '~/utils/print/html'
import { LETTERHEAD_ADDRESS, LETTERHEAD_PHONE } from './brand'

export type DocumentLetterhead = {
  businessName: string
  businessDescription?: string
  logoUrl?: string
  businessAddress?: string
  businessPhone?: string
}

/** The invoice.png letterhead, reused by every browser document. */
export function buildLetterheadHtml(input: DocumentLetterhead): string {
  const logo = absoluteAssetUrl(input.logoUrl || '/logo.png')
  return `<header class="inv-letterhead">
    <div class="inv-logo"><img src="${escapeHtml(logo)}" alt=""></div>
    <p class="inv-company-name">${escapeHtml(input.businessName)}</p>
    <div class="inv-company">
      ${[input.businessDescription, LETTERHEAD_ADDRESS, LETTERHEAD_PHONE].filter(Boolean).map(line => `<p class="inv-company-line">${escapeHtml(line)}</p>`).join('')}
    </div>
  </header>`
}

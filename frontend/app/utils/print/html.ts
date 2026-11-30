/** Escape user-facing values before inserting them into a print document. */
export function escapeHtml(value: unknown): string {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

/** Invoice paper size — A4 only (business decision 2026-11; A5 removed). */
export type PrintPaperSize = 'A4'

/** Shared geometry for item columns and the aligned totals amount boxes. */
const INVOICE_PRICE_WIDTH = 8
const INVOICE_AMOUNT_WIDTH = 15

/** Hidden-iframe dimensions (A4 portrait). */
export const PRINT_IFRAME_SIZES: Record<PrintPaperSize, { width: string, height: string }> = {
  A4: { width: '210mm', height: '297mm' },
}

/**
 * Bundled Khmer font first so print/PDF never depends on the cashier's
 * installed fonts or on a remote Google Fonts request. Hanuman (SIL OFL) is
 * vendored under `public/fonts` and covers Khmer + Latin in one family, which
 * is also what the backend PDF exporter embeds.
 */
const PRINT_FONT_STACK = '"Hanuman", "Khmer OS Content", "Khmer OS", "Noto Sans Khmer", sans-serif'

/**
 * Local @font-face rules for the print iframe. The iframe does not inherit the
 * app's font faces, and offline/private-LAN printers must not need the network.
 */
export const PRINT_FONT_FACES = `
@font-face {
  font-family: "Hanuman";
  src: url("/fonts/Hanuman-Regular.ttf") format("truetype");
  font-weight: 400;
  font-style: normal;
  font-display: swap;
}
@font-face {
  font-family: "Hanuman";
  src: url("/fonts/Hanuman-Bold.ttf") format("truetype");
  font-weight: 700;
  font-style: normal;
  font-display: swap;
}`

/**
 * Print paper metrics (A4 only). The style carries its own mm layout budget
 * so filler rows are computed for the exact paper — never a hardcoded row
 * count.
 */
export const PAPER_STYLES: Record<PrintPaperSize, {
  page: 'A4'
  marginMm: number
  scalePx: number
  /** Printable height after @page margins (mm). */
  printableMm: number
  /** Product/filler line-row height on paper (mm). */
  rowMm: number
  /** Estimated table-header row height (mm). */
  tableHeadMm: number
  /** Estimated title + customer/cashier meta block (mm). */
  headerMm: number
  /** Estimated totals + signatures block, kept together as one unit (mm). */
  footerMm: number
  /** Page-1 slack so rounding never spills the footer onto page 2 (mm). */
  safetyMm: number
}> = {
  // A4: 297mm page − 2 × 5mm margins. rowMm includes a little extra padding.
  // headerMm/footerMm are CALIBRATED to the rendered letterhead/info block
  // (~72mm) and the notes + totals + SIGNATURES block (~95mm incl. the fixed
  // margin above the signature lines) so the filler rows can never push the
  // bilingual signature captions off the sheet.
  A4: {
    page: 'A4',
    marginMm: 5,
    scalePx: 1,
    printableMm: 287,
    rowMm: 6.5,
    tableHeadMm: 14,
    headerMm: 72,
    footerMm: 95,
    safetyMm: 5,
  },
}

/** Base (A4-scale) invoice px metrics used by printPageCss. */
const BASE_PX = {
  font: 13,
  title: 20,
  meta: 16,
  padX: 3,
  padY: 3,
  signsTop: 24,
  signsGap: 24,
} as const

/**
 * Flexible, settings-driven print style (Administration → invoice settings).
 * Everything optional; tuned defaults apply when a value is missing/invalid.
 * Logo metrics are the tuned fit: 210% width, −47% left offset, 160px cap.
 */
export type PrintStyleOverride = {
  logoScale?: number
  rowHeightMm?: number
  headerRowMm?: number
}

const LOGO_BASE = { width: 100, offset: 0, maxHeight: 160 }
const DEFAULT_HEADER_ROW_MM = 5

function clampNumber(value: unknown, min: number, max: number): number | undefined {
  const parsed = Number(value)
  if (!Number.isFinite(parsed)) return undefined
  return Math.min(max, Math.max(min, parsed))
}

export function effectivePaperStyle(size: PrintPaperSize, override?: PrintStyleOverride) {
  const base = PAPER_STYLES[size]
  return {
    ...base,
    rowMm: clampNumber(override?.rowHeightMm, 4, 12) ?? base.rowMm,
    headerRowMm: clampNumber(override?.headerRowMm, 3, 10) ?? DEFAULT_HEADER_ROW_MM,
    logoScale: clampNumber(override?.logoScale, 25, 300) ?? 100,
  }
}

/**
 * Page CSS for a paper size. Shop-form invoice: underlined title, larger
 * meta, gray header, empty filler rows sized to the page-1 budget left after
 * the fixed blocks, totals aligned to Price | Amount (no top border
 * on summary cells).
 */
export function printPageCss(size: PrintPaperSize, override?: PrintStyleOverride): string {
  const style = effectivePaperStyle(size, override)
  const px = (value: number) => `${Math.round(value * style.scalePx * 100) / 100}px`
  const pad = `${px(BASE_PX.padY)} ${px(BASE_PX.padX)}`
  return `${PRINT_FONT_FACES}
@page { size: ${style.page} portrait; margin: ${style.marginMm}mm; }
html, body, table, th, td, p, span, strong {
  margin: 0;
  font-family: ${PRINT_FONT_STACK};
}
html, body {
  padding: 0;
  background: #fff;
  color: #000;
  font-size: ${px(BASE_PX.font)};
  line-height: 1.3;
  font-weight: 400;
}
.doc { width: 100%; }
.invoice-page {
  position: relative;
  box-sizing: border-box;
  width: 100%;
  height: ${style.printableMm}mm;
  overflow: hidden;
  break-after: page;
  page-break-after: always;
}
.invoice-page.last {
  break-after: auto;
  page-break-after: auto;
}
/* Purchases flow over additional portrait sheets instead of clipping posted
   lines/totals at the invoice renderer's fixed-height page boundary. */
.invoice-page.purchase-document {
  height: auto;
  min-height: ${style.printableMm - style.safetyMm}mm;
  overflow: visible;
}
.page-number {
  position: absolute;
  top: 0;
  right: 0;
  font-size: ${px(BASE_PX.font - 2)};
  font-weight: 400;
}
/* Balanced side columns center the title/details on the physical sheet;
   the logo remains centered in the left-hand zone of the reference form. */
.inv-letterhead {
  position: relative;
  display: grid;
  grid-template-columns: 20% 60% 20%;
  grid-template-rows: auto auto;
  row-gap: ${px(2)};
  align-items: center;
  align-content: center;
  min-height: ${px(100)};
  margin: 0 0 ${px(4)};
}
.inv-logo {
  position: absolute;
  /* Left edge flush with the letterhead zone = same left line as the table. */
  left: 0;
  top: 50%;
  transform: translateY(-50%);
  width: 20%;
  box-sizing: border-box;
  padding: 0;
}
.inv-logo img {
  display: block;
  /* Full logo, never cropped: contained in its left zone, left-aligned. */
  width: 100%;
  margin: 0;
  max-height: ${px(LOGO_BASE.maxHeight * style.logoScale / 100)};
  object-fit: contain;
  object-position: left center;
}
.inv-company {
  grid-column: 2;
  grid-row: 2;
  min-width: 0;
  text-align: center;
}
.inv-company-name {
  grid-column: 2;
  grid-row: 1;
  text-align: center;
  font-size: ${px(BASE_PX.title + 6)};
  font-weight: 700;
  line-height: 1.25;
  overflow-wrap: anywhere;
}
.inv-company-line {
  font-size: ${px(BASE_PX.font - 3)};
  line-height: 1.35;
  white-space: pre-line;
  overflow-wrap: anywhere;
}
/* Customer block (left) + invoice meta (right). */
.inv-info {
  display: flex;
  justify-content: space-between;
  gap: 14px;
  margin: 0 0 ${px(6)};
}
.inv-info-left {
  flex: 0 1 55%;
  font-size: ${px(BASE_PX.font)};
  line-height: 1.5;
}
.inv-info-right {
  flex: 1 1 45%;
  display: grid;
  grid-template-columns: 32% 68%;
  text-align: left;
  font-size: ${px(BASE_PX.font)};
  line-height: 1.5;
}
.inv-info p { margin: 0 0 2px; }
.inv-field { display: grid; grid-template-columns: 48% 52%; margin-bottom: 3px; align-items: start; }
.inv-document-meta .inv-field { grid-template-columns: 48% 52%; }
.inv-field strong { font-weight: 400; overflow-wrap: anywhere; padding-left: 4px; }
.inv-field small, .inv-summary small, .signs small { display: block; font: 11px/1.4 Georgia, "Times New Roman", serif; }
.inv-document-meta { padding-left: 8px; }
/* Field names read as the underlined captions on the supplied invoice form. */
.inv-label { font-weight: 400; text-decoration: underline; text-underline-offset: 2px; }
.inv-info strong { font-weight: 700; }
/* Invoice number is the one highlighted value on the form (red). */
.inv-no { color: #d81e26; }
.inv-title {
  font-size: ${px(BASE_PX.title - 1)};
  font-weight: 700;
  margin: 0 0 ${px(7)} !important;
  text-align: center;
}
.inv-title span { display: block; }
.inv-title span:last-child {
  margin-top: ${px(1)};
  font-size: ${px(BASE_PX.title - 3)};
  font-weight: 400;
  letter-spacing: 0.02em;
}
.title {
  text-align: center;
  font-size: ${px(BASE_PX.title)};
  font-weight: 700;
  margin: 0 0 10px;
  text-decoration: underline;
  text-underline-offset: 4px;
}
.meta {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 10px;
  font-size: ${px(BASE_PX.meta)};
  font-weight: 700;
}
.meta p {
  margin: 0 0 5px;
  font-weight: 700;
  font-size: ${px(BASE_PX.meta)};
  line-height: 1.45;
}
.meta strong { font-weight: 700; }
.meta .right { text-align: right; }
table { width: 100%; border-collapse: collapse; }
table.lines {
  table-layout: fixed;
  border: 0.5px solid #000;
}
/* Multi-page sales: repeat the header row and never split an item row. */
table.lines thead { display: table-header-group; }
table.lines tbody tr {
  /* Uniform line height for product AND filler rows so the layout budget
     (rowMm) matches what the printer renders. */
  height: ${style.rowMm}mm;
  page-break-inside: avoid;
  break-inside: avoid;
}
th, td {
  border: 0.5px solid #000;
  padding: ${pad};
  vertical-align: middle;
  font-weight: 400;
}
th {
  background: #e8e8e8;
  font-weight: 700;
  text-align: center;
  line-height: 1.2;
}
th.num { text-align: center; }
td.num { text-align: right; }
/* Unit / Qty / Price read centred on the product lines. */
td.center, th.center { text-align: center; }
td.product { text-align: center; font-weight: 400; word-wrap: break-word; overflow-wrap: anywhere; }
/* Compact product text; headings retain their stronger visual hierarchy. */
table.lines th, table.lines td {
  padding: ${px(BASE_PX.padY)} ${px(BASE_PX.padX)};
  font-size: ${px(BASE_PX.font - 1)};
}
table.lines thead th {
  background: #dce6f1;
  -webkit-print-color-adjust: exact;
  print-color-adjust: exact;
  padding: ${px(2)} ${px(BASE_PX.padX)};
  line-height: 1.15;
}
table.lines thead th span {
  display: block;
  font-size: ${px(BASE_PX.font - 3)};
  font-weight: 400;
}
.purchase-document table.lines thead th {
  font-size: ${px(BASE_PX.font - 1)};
  overflow-wrap: anywhere;
}
.purchase-document table.lines td.num {
  font-size: ${px(BASE_PX.font - 1)};
  white-space: normal;
  overflow-wrap: anywhere;
}
table.lines thead .head-en th {
  font-size: ${px(BASE_PX.font - 2)};
  font-family: Georgia, "Times New Roman", serif;
  font-weight: 400;
}
/* Invoice header cells: modest height so wrapped Khmer/English captions
   stay readable but the header stays compact (purchase documents keep
   their own header). Height is settings-driven; two rows must stay within
   the tableHeadMm budget. */
.invoice-page:not(.purchase-document) table.lines thead th {
  height: ${style.headerRowMm}mm;
  padding: ${px(2)} ${px(BASE_PX.padX)};
  vertical-align: middle;
}
table.lines tbody td {
  border-top: 0;
  border-bottom: 0;
  vertical-align: top;
}
table.lines tbody tr:first-child td { padding-top: ${px(5)}; }
tr.empty.stretch td {
  padding: 0;
  vertical-align: top;
}
.num { white-space: nowrap; }
.col-no { width: 4.5%; }
.col-product { width: 46.5%; }
.col-height { width: 6.5%; }
.col-width { width: 6.5%; }
.col-area { width: 6.5%; }
.col-qty { width: 6.5%; }
.col-price { width: ${INVOICE_PRICE_WIDTH}%; }
.col-amount { width: ${INVOICE_AMOUNT_WIDTH}%; }
/* Totals + signatures are one atomic block: never split, never orphaned
   onto an extra page. Short sales keep them on page 1 (filler rows reserve
   the space); long sales push the whole block to the last page. */
.doc-footer {
  break-inside: avoid;
  page-break-inside: avoid;
}
.totals { margin: 0; width: 100%; }
/* The amount half spans Unit Price + Amount exactly; its label sits left. */
table.inv-summary {
  width: ${(INVOICE_PRICE_WIDTH + INVOICE_AMOUNT_WIDTH) * 2}%;
  flex: none;
  table-layout: fixed;
  border-collapse: collapse;
}
.inv-footer-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0;
}
.inv-thanks {
  flex: 1;
  min-width: 0;
  box-sizing: border-box;
  padding: ${px(18)} ${px(26)} 0;
  font-size: ${px(BASE_PX.font)};
  line-height: 1.55;
}
.inv-thanks p:first-child { font-weight: 700; }
.document-notes { color: #c8272a; font-size: 11px; line-height: 1.45; }
.document-notes > p { text-decoration: underline; margin: 0 0 4px; }
.document-notes ul { margin: 0; padding-left: 14px; list-style: disc; }
.document-notes li { margin: 0 0 2px; }
table.inv-summary td {
  padding: ${pad};
  vertical-align: middle;
  border: 0.5px solid #000;
}
table.inv-summary td.label { text-align: right; font-weight: 400; border: 0; width: 50%; }
table.inv-summary td.num { text-align: right; white-space: nowrap; width: 50%; }
/* Invoice totals block: every label and amount sits centered (user request). */
.invoice-page table.inv-summary td.label { text-align: center; }
.invoice-page table.inv-summary td.num { text-align: center; }
table.inv-summary tr.grand td.label {
  font-weight: 700;
}
table.inv-summary tr.grand td.num { font-weight: 700; }
/* Exchange-rate row: a small informational line at the bottom of the totals. */
table.inv-summary tr.rate td {
  font-size: 10px;
  line-height: 1.35;
  padding-top: 2px;
  padding-bottom: 2px;
}
.signs {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: ${px(BASE_PX.signsGap)};
  width: 55%;
  margin-top: ${px(BASE_PX.signsTop + 66)};
  text-align: center;
}
.signs .sign { min-width: 0; }
.signs .line {
  margin: 28px auto 6px;
  width: 85%;
}
.signs p { margin: 0; font-weight: 700; }
.note { margin-top: 8px; }
`
}

/** Absolute URL for a logo asset so it resolves inside the print iframe. */
export function absoluteAssetUrl(url?: string): string {
  const raw = String(url || '').trim()
  if (!raw) return ''
  if (/^(https?:|data:|blob:)/i.test(raw)) return raw
  if (typeof window !== 'undefined' && raw.startsWith('/')) return `${window.location.origin}${raw}`
  return raw
}

/**
 * Full standalone HTML document for a print payload. Used by the hidden print
 * iframe AND by the on-screen preview, so the preview is byte-identical to what
 * the printer receives (docs/03: preview and print share one renderer).
 */
export function buildPrintDocumentHtml(
  html: string,
  options?: { title?: string, paperSize?: PrintPaperSize, css?: string },
): string {
  const paperSize = options?.paperSize ?? 'A4'
  return `<!DOCTYPE html>
<html lang="km">
<head>
  <meta charset="utf-8">
  <title>${escapeHtml(options?.title ?? 'Print')}</title>
  <style>${options?.css ?? printPageCss(paperSize)}</style>
</head>
<body>${html}</body>
</html>`
}

/**
 * Print a standalone HTML document from a hidden iframe.
 * Modal/page print CSS cannot see Teleport/dialog content, which produced a blank preview.
 * The OS print dialog still appears — browsers do not allow silent printing from a website.
 */
export function printHtmlDocument(
  html: string,
  title = 'Print',
  options?: { paperSize?: PrintPaperSize, css?: string },
): Promise<void> {
  return new Promise((resolve) => {
    if (typeof document === 'undefined') {
      resolve()
      return
    }

    const paperSize = options?.paperSize ?? 'A4'
    const iframeSize = PRINT_IFRAME_SIZES[paperSize]
    const iframe = document.createElement('iframe')
    iframe.setAttribute('title', title)
    iframe.setAttribute('aria-hidden', 'true')
    Object.assign(iframe.style, {
      position: 'fixed',
      left: '-10000px',
      top: '0',
      width: iframeSize.width,
      height: iframeSize.height,
      border: '0',
      pointerEvents: 'none',
    })
    document.body.appendChild(iframe)

    const frameWindow = iframe.contentWindow
    const frameDoc = iframe.contentDocument || frameWindow?.document
    if (!frameWindow || !frameDoc) {
      iframe.remove()
      resolve()
      return
    }

    let settled = false
    const finish = () => {
      if (settled) return
      settled = true
      window.setTimeout(() => iframe.remove(), 500)
      resolve()
    }

    frameWindow.addEventListener('afterprint', finish, { once: true })
    frameDoc.open()
    frameDoc.write(buildPrintDocumentHtml(html, { title, paperSize, css: options?.css }))
    frameDoc.close()

    const trigger = () => {
      try {
        frameWindow.focus()
        // Most browsers block until the OS print dialog closes; iframe
        // `afterprint` is unreliable, so resolve as soon as print() returns.
        frameWindow.print()
      }
      catch {
        // ignore — still finish below
      }
      finish()
      // Non-blocking print() engines: short fallback if neither return nor afterprint ran.
      window.setTimeout(finish, 2000)
    }

    const startPrint = () => {
      const fonts = frameDoc.fonts
      if (fonts?.ready) {
        void fonts.ready.then(() => window.setTimeout(trigger, 50)).catch(() => window.setTimeout(trigger, 80))
        return
      }
      window.setTimeout(trigger, 80)
    }

    if (frameDoc.readyState === 'complete') startPrint()
    else iframe.addEventListener('load', startPrint, { once: true })
  })
}

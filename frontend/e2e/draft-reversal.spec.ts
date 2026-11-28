import { expect, test, type Page } from '@playwright/test'

/**
 * Browser flows for the 0041 features against the REAL API:
 *
 * 1. purchase draft lifecycle (Save Draft → Purchase Report DRAFT row →
 *    Confirm → final STI number + payment);
 * 2. payment reversal (Finance → Payments row menu → mandatory reason →
 *    compensating negative row) on the payment the draft confirmation
 *    created, so the flow is self-contained.
 *
 * Uses E2E credentials from the environment (a temporary verifier account;
 * never the production administrator). Scratch documents created here are the
 * disclosed E2E artifacts on the development database.
 */

const email = process.env.E2E_ADMIN_EMAIL || 'admin@gmail.com'
const password = process.env.E2E_ADMIN_PASSWORD || '123456'

async function login(page: Page) {
  await page.goto('/auth/login')
  await page.locator('input[type="email"]').fill(email)
  await page.locator('input[type="password"]').fill(password)
  await page.locator('button[type="submit"]').click()
  await page.waitForURL(url => !url.pathname.startsWith('/auth'), { timeout: 30_000 })
}

test('purchase draft: save → confirm → then reverse its payment', async ({ page }) => {
  await login(page)

  // ------------------------------------------------ 1) create + save draft
  await page.goto('/inventory/purchases/new')
  await page.waitForLoadState('networkidle')
  const lineRow = page.locator('table tbody tr').first()
  await lineRow.getByRole('button', { name: 'Show popup' }).first().click()
  await page.getByRole('option', { name: /E2E Sample Product/i }).first().click()
  // Quantity (3rd spinbutton: after Height/Width) and unit cost.
  await lineRow.getByRole('spinbutton').nth(2).fill('2')
  await lineRow.getByRole('spinbutton').nth(3).fill('5')
  // Save Draft (banner button, NOT the primary Submit).
  await page.getByRole('button', { name: /save draft/i }).click()
  await expect(page.getByText(/draft saved/i).first()).toBeVisible({ timeout: 20_000 })
  await expect(page).toHaveURL(/reports\/purchases/)

  // ------------------------------------- 2) the report shows a DRAFT row
  await page.waitForLoadState('networkidle')
  const draftRow = page.locator('table tbody tr', { hasText: 'DRAFT' }).first()
  await expect(draftRow).toBeVisible({ timeout: 20_000 })
  await expect(draftRow).toContainText('$0.00') // paid amount stays zero

  // ----------------------------------------------- 3) confirm exactly once
  await draftRow.getByRole('button', { name: 'Actions' }).click()
  await page.getByRole('menuitem', { name: /confirm purchase/i }).click()
  // The confirm dialog's primary button is labeled "Submit" — scope to the
  // dialog so the page's own Submit CTA behind the overlay is never clicked.
  const confirmDialog = page.getByRole('dialog')
  await expect(confirmDialog).toBeVisible()
  await confirmDialog.getByRole('button', { name: /^submit$/i }).click()
  await expect(page.getByText(/purchase confirmed/i).first()).toBeVisible({ timeout: 20_000 })

  // ------------------------------------- 4) reverse the created payment
  await page.goto('/finance/payments')
  await page.waitForLoadState('networkidle')
  const reversible = page
    .locator('table tbody tr')
    .filter({ has: page.getByRole('button', { name: 'Actions' }) })
    .first()
  await expect(reversible).toBeVisible({ timeout: 20_000 })
  await reversible.getByRole('button', { name: 'Actions' }).click()
  await page.getByRole('menuitem', { name: /reverse payment/i }).click()

  // A reason is mandatory: the confirm button stays disabled while empty.
  const dialog = page.getByRole('dialog')
  await expect(dialog).toBeVisible()
  const submit = dialog.getByRole('button', { name: /reverse payment/i }).last()
  await expect(submit).toBeDisabled()
  await dialog.locator('textarea').fill('e2e reversal check')
  await expect(submit).toBeEnabled()
  await submit.click()
  await expect(page.getByText(/payment reversed/i).first()).toBeVisible({ timeout: 20_000 })

  // The ledger shows the compensating negative entry next to the original.
  await page.waitForLoadState('networkidle')
  await expect(page.locator('table tbody tr', { hasText: '-$' }).first()).toBeVisible({
    timeout: 20_000,
  })
})

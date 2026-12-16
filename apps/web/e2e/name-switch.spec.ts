/** E2E: the switch for drafts from the calendar on the new diary page (row 80). Own user: it makes diaries. */

import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'
import { AGREED_AT } from './agreed'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const LABEL = 'Start drafts from my calendar'
const user = { email: '', token: '' }

test.beforeAll(async () => {
  const ctx = await playwrightRequest.newContext()
  user.email = `e2e-name-switch-${Date.now()}-${Math.random().toString(36).slice(2)}@example.com`
  const r = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email: user.email, password: 'Password1!' } })
  if (!r.ok()) throw new Error(`Register failed: ${r.status()} ${await r.text()}`)
  user.token = ((await r.json()) as { access_token: string }).access_token
  await ctx.dispose()
})

async function signIn(page: Page) {
  await page.route(`${API}/v1/auth/refresh`, (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ access_token: user.token }) }),
  )
  await page.route(`${API}/v1/auth/me`, (route) =>
    route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ ai_agreed_at: AGREED_AT, id: 'test-user', email: user.email, display_name: null }),
    }),
  )
}

test('switched off with the keyboard, the rule is made off and can be turned on', async ({ page }) => {
  await signIn(page)
  await page.goto('/diaries/new')
  await page.getByLabel('Name', { exact: true }).fill('Switch diary')
  await page.getByRole('button', { name: 'My child' }).click()
  await page.getByLabel(/their name/i).fill('Emma')
  const toggle = page.getByRole('switch', { name: LABEL })
  await expect(toggle).toBeChecked()
  await page.keyboard.press('Tab')
  await expect(toggle).toBeFocused()
  await page.keyboard.press('Space')
  await expect(toggle).not.toBeChecked()
  await page.getByRole('button', { name: 'Create diary' }).click()
  await page.waitForURL(/\/diaries\/(?!new$)[^/]+$/, { timeout: 15_000 })
  const diaryId = page.url().split('/').pop() as string

  await page.goto(`/diaries/${diaryId}/rules`)
  await expect(page.getByText('Events that mention Emma', { exact: true })).toBeVisible()
  await expect(page.getByText('Disabled', { exact: true })).toBeVisible()
  // Row 84: Apply is gray on a rule that is off, and says why.
  const apply = page.getByRole('button', { name: 'Apply', exact: true })
  await expect(apply).toBeDisabled()
  await expect(page.getByText('Turn this rule on to use it on past days.')).toBeVisible()
  await page.getByRole('button', { name: 'Enable', exact: true }).click()
  await expect(page.getByText('Active', { exact: true })).toBeVisible()
  await expect(page.getByText('Turn this rule on to use it on past days.')).toHaveCount(0)
  await apply.click()
  await expect(page.getByText('Queued ✓')).toBeVisible()
})

test('fits a phone with a very long name, in light and dark', async ({ page }) => {
  await signIn(page)
  await page.setViewportSize({ width: 390, height: 844 })
  for (const colorScheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme })
    await page.goto('/diaries/new')
    await page.getByLabel(/their name/i).fill('x'.repeat(100))
    const toggle = page.getByRole('switch', { name: LABEL })
    await expect(toggle).toBeVisible()
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth),
    ).toBeLessThanOrEqual(0)
    const row = await page.locator('.switch-row').boundingBox()
    expect(row?.height).toBeGreaterThanOrEqual(44)
    await page.getByLabel(/their name/i).fill('Emma')
    await page.screenshot({ path: test.info().outputPath(`on-${colorScheme}.png`) })
    await page.getByText(LABEL).click()
    await expect(toggle).not.toBeChecked()
    // Off after a tap looks off: the focused field's blue border is also the colour of "on".
    const colors = await toggle.evaluate((el) => [
      getComputedStyle(el).borderTopColor, getComputedStyle(el, '::before').backgroundColor,
    ])
    expect(colors[0]).toBe(colors[1])
    await page.waitForTimeout(300)
    await page.screenshot({ path: test.info().outputPath(`off-${colorScheme}.png`) })
  }
})

/**
 * E2E: the month view of a diary (backlog P-7), on a 360 px phone. The owner sees published
 * days and drafts; Grandma, a viewer, sees published ones only, and her arrows stop at the last
 * month she may know about. One entry on a day opens it, several open a list, and Back
 * returns to the same month. By keyboard, only marked days are stops.
 */

import { test, expect, request as playwrightRequest, type Browser, type Page } from '@playwright/test'
import { confirmEmail } from './email'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'
const PHONE = { width: 360, height: 740 }

const overflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)

async function openSignedIn(browser: Browser, email: string) {
  const context = await browser.newContext({ viewport: PHONE, locale: 'en-US' })
  const page = await context.newPage()
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/(diaries|feed)$/, { timeout: 15_000 })
  return page
}

test('a month of the diary, for its owner and for a viewer', async ({ browser }) => {
  test.setTimeout(120_000)
  const stamp = Date.now()
  const ownerEmail = `e2e-month-owner-${stamp}@example.com`
  const viewerEmail = `e2e-month-viewer-${stamp}@example.com`

  const ctx = await playwrightRequest.newContext()
  async function post(url: string, headers: Record<string, string>, data?: unknown) {
    const r = await ctx.post(`${API}${url}`, { headers, data })
    if (!r.ok()) throw new Error(`POST ${url}: ${r.status()} ${await r.text()}`)
    return (r.status() === 204 ? {} : await r.json()) as Record<string, string>
  }
  async function register(email: string, display_name: string) {
    const { access_token } = await post('/v1/auth/register', {}, { ai_agreement: true, email, password, display_name })
    return { Authorization: `Bearer ${access_token}` }
  }
  const owner = await register(ownerEmail, 'Sam')
  const viewer = await register(viewerEmail, 'Grandma')
  await confirmEmail(viewerEmail)
  const { id: diaryId } = await post('/v1/diaries', owner, { name: 'Family Diary', timezone: 'UTC' })
  const { token } = await post(`/v1/diaries/${diaryId}/invitations`, owner, { email: viewerEmail, role: 'viewer' })
  await post(`/v1/invitations/${token}/accept`, viewer)
  async function entry(title: string, entry_date: string, entry_end_date: string | null, publish = true) {
    const { id } = await post(`/v1/diaries/${diaryId}/entries`, owner, { title, entry_date, entry_end_date, body_markdown: 'Text.' })
    if (publish) await post(`/v1/entries/${id}/publish`, owner)
    return id
  }
  const swings = await entry('Swings', '2026-03-14', null)
  await entry('Beach trip', '2026-01-30', '2026-02-02')
  await entry('Pancakes', '2026-03-20', null)
  await entry('Library', '2026-03-20', null)
  await entry('Hidden draft', '2026-05-05', null, false)

  // 1. Grandma: from the diary to its newest published month. Nothing points at the draft in May.
  const page = await openSignedIn(browser, viewerEmail)
  await page.goto(`/diaries/${diaryId}`)
  await page.getByRole('link', { name: 'Month view' }).click()
  await expect(page.getByRole('table', { name: 'March 2026' })).toBeVisible({ timeout: 10_000 })
  await expect(page.getByRole('button', { name: 'Next month' })).toHaveAttribute('aria-disabled', 'true')
  await expect(page.getByText('3 entries in March 2026')).toBeVisible()
  expect(await overflow(page)).toBe(0)

  // 2. A day with one entry opens it, and Back returns to the month it was opened from.
  await page.getByRole('button', { name: 'Previous month' }).click()
  await expect(page.getByRole('link', { name: /: Beach trip$/ })).toHaveCount(2)
  await page.getByRole('link', { name: 'Monday, February 2, 2026: Beach trip' }).click()
  await page.waitForURL(/\/entries\//)
  await page.goBack()
  await expect(page.getByRole('table', { name: 'February 2026' })).toBeVisible({ timeout: 10_000 })
  await page.getByRole('button', { name: 'Previous month' }).click()
  await expect(page.getByText('1 entry in January 2026')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Previous month' })).toHaveAttribute('aria-disabled', 'true')

  // 3. A day with two shows both.
  await page.getByRole('button', { name: 'Next month' }).click()
  await page.getByRole('button', { name: 'Next month' }).click()
  await page.getByRole('button', { name: 'Friday, March 20, 2026: 2 entries' }).click()
  const list = page.getByRole('region', { name: 'Friday, March 20, 2026' })
  await expect(list.getByRole('link')).toHaveCount(2)
  await expect(list.getByRole('heading')).toBeInViewport()

  // 4. By keyboard: after "Next month" comes the first marked day, and Enter opens it.
  await page.getByRole('button', { name: 'Next month' }).focus()
  await page.keyboard.press('Tab')
  await expect(page.getByRole('link', { name: 'Saturday, March 14, 2026: Swings' })).toBeFocused()
  await page.keyboard.press('Enter')
  await page.waitForURL(new RegExp(`/entries/${swings}\\?month=2026-03$`))
  // The page's own way back leads to the same month.
  await page.getByRole('link', { name: '← March 2026' }).click()
  await page.waitForURL(/\/calendar\?month=2026-03$/)
  await expect(page.getByRole('link', { name: 'Saturday, March 14, 2026: Swings' })).toBeVisible()

  // 5. The owner opens on May, where his draft is, marked as one.
  const own = await openSignedIn(browser, ownerEmail)
  await own.goto(`/diaries/${diaryId}/calendar`)
  await expect(own.getByRole('link', { name: 'Tuesday, May 5, 2026: Hidden draft, draft' })).toBeVisible({ timeout: 10_000 })
  await own.getByLabel('Go to month').selectOption({ label: 'January 2026' })
  await expect(own.getByText('1 entry in January 2026')).toBeVisible()
  expect(await overflow(own)).toBe(0)

  await ctx.dispose()
})

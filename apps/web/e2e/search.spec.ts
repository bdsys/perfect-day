/**
 * E2E: searching a diary (backlog P-5), on a 360 px phone. Grandma, a viewer, finds a published
 * entry by a word in its text, whatever the accent, opens it, and Back brings her search back.
 * A draft's words find nothing for her and are found, marked as a draft, for the owner. What is
 * typed never shows up in an address, the browser's or one the page calls.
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

test('a viewer and the owner search a diary', async ({ browser }) => {
  test.setTimeout(120_000)
  const stamp = Date.now()
  const ownerEmail = `e2e-search-owner-${stamp}@example.com`
  const viewerEmail = `e2e-search-viewer-${stamp}@example.com`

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
  async function entry(title: string, entry_date: string, body_markdown: string, publish: boolean) {
    const { id } = await post(`/v1/diaries/${diaryId}/entries`, owner, { title, entry_date, body_markdown })
    if (publish) await post(`/v1/entries/${id}/publish`, owner)
    return id
  }
  const zoo = await entry('Zoo day', '2026-03-14', 'We fed the giraffes with José.', true)
  await entry('Pancakes', '2026-03-20', 'Breakfast for dinner.', true)
  await entry('Party plans', '2026-05-05', 'A giraffe cake, but it is a surprise.', false)

  const page = await openSignedIn(browser, viewerEmail)
  const addresses: string[] = []
  page.on('request', (r) => addresses.push(r.url()))
  page.on('framenavigated', (f) => addresses.push(f.url()))
  await page.goto(`/diaries/${diaryId}`)
  const box = page.getByRole('searchbox', { name: 'Search this diary' })
  await box.fill('jose GIRAFFE')
  await expect(page.getByText('1 entry found')).toBeVisible({ timeout: 10_000 })
  await expect(page.getByText('Pancakes')).toHaveCount(0)
  // The words found are marked, accents and capitals or not.
  await expect(page.locator('.found-word')).toHaveText(['giraffe', 'José'])
  expect(await overflow(page)).toBe(0)
  await box.press('Enter')
  await page.getByRole('link', { name: /Zoo day/ }).click()
  await page.waitForURL(new RegExp(`/entries/${zoo}$`))
  await page.goBack()
  await expect(box).toHaveValue('jose GIRAFFE', { timeout: 10_000 })
  await expect(page.getByRole('link', { name: /Zoo day/ })).toBeVisible()

  await box.fill('surprise')
  await expect(page.getByText('No entries found')).toBeVisible()
  await box.fill('')
  await expect(page.getByRole('link', { name: /Pancakes/ })).toBeVisible()
  expect(addresses.filter((a) => /jose|giraffe|surprise/i.test(a))).toEqual([])

  const own = await openSignedIn(browser, ownerEmail)
  await own.goto(`/diaries/${diaryId}`)
  await own.getByRole('searchbox', { name: 'Search this diary' }).fill('surprise')
  const draft = own.getByRole('link', { name: /Party plans/ })
  await expect(draft).toBeVisible({ timeout: 10_000 })
  await expect(draft).toContainText('draft')

  await ctx.dispose()
})

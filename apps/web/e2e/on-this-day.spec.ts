/**
 * E2E: "On this day" (P-1). An entry dated this day last year, with a photo, shows above the
 * Feed for the person the diary is shared with, and above the entries on the owner's own
 * diary page. Tapping it opens the entry. A draft from the same day never shows. Neither page
 * scrolls sideways on a narrow phone, in light or dark.
 */

import fs from 'node:fs'
import path from 'node:path'
import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'
import { confirmEmail } from './email'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'
const PHONE = { width: 360, height: 740 }

/** Today, some years back, in UTC (the diary's zone). On 29 February: the last one. */
function thisDayBefore(): { day: string; ago: string } {
  const now = new Date()
  const years = now.getUTCMonth() === 1 && now.getUTCDate() === 29 ? 4 : 1
  return {
    day: `${now.getUTCFullYear() - years}${now.toISOString().slice(4, 10)}`,
    ago: years === 1 ? '1 year ago' : `${years} years ago`,
  }
}

async function signIn(page: Page, email: string) {
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
}

const overflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)

test('On this day: family sees it in the Feed, the owner on their diary', async ({ browser }) => {
  const stamp = Date.now()
  const ownerEmail = `e2e-otd-owner-${stamp}@example.com`
  const momEmail = `e2e-otd-mom-${stamp}@example.com`
  const { day, ago } = thisDayBefore()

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
  const mom = await register(momEmail, 'Grandma Jo')
  await confirmEmail(momEmail)
  const { id: diaryId } = await post('/v1/diaries', owner, { name: 'Family Diary', timezone: 'UTC' })
  const { token: invite } = await post(`/v1/diaries/${diaryId}/invitations`, owner, { email: momEmail, role: 'viewer' })
  await post(`/v1/invitations/${invite}/accept`, mom)
  const { id: entryId } = await post(`/v1/diaries/${diaryId}/entries`, owner, {
    entry_date: day, title: 'First snow', body_markdown: 'We made a snowman.',
  })
  const upload = await ctx.post(`${API}/v1/photos`, {
    headers: { ...owner, 'Content-Type': 'image/jpeg' },
    data: fs.readFileSync(path.join(__dirname, 'fixtures/sample.jpg')),
  })
  if (!upload.ok()) throw new Error(`Upload: ${upload.status()} ${await upload.text()}`)
  const { id: photoId } = (await upload.json()) as { id: string }
  await post(`/v1/entries/${entryId}/photos`, owner, { photo_id: photoId })
  await post(`/v1/entries/${entryId}/publish`, owner)
  await post(`/v1/diaries/${diaryId}/entries`, owner, { entry_date: day, title: 'Still a draft' })

  for (const [who, email, headers, url] of [
    ['mom', momEmail, mom, '/feed'],
    ['owner', ownerEmail, owner, `/diaries/${diaryId}`],
  ] as const) {
    const browserCtx = await browser.newContext({ viewport: PHONE })
    const page = await browserCtx.newPage()
    await signIn(page, email)
    await page.waitForURL(/\/(feed|diaries)$/, { timeout: 15_000 })
    const card = page.getByRole('region', { name: 'On this day' })
    for (const theme of ['light', 'dark']) {
      const r = await ctx.patch(`${API}/v1/auth/me`, { headers, data: { theme } })
      if (!r.ok()) throw new Error(`Theme: ${r.status()} ${await r.text()}`)
      await page.goto(url)
      await expect(card.getByRole('link')).toHaveCount(1, { timeout: 10_000 })
      await expect(card).toContainText(who === 'mom' ? `${ago} · Family Diary` : ago)
      await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
      const photo = card.locator('img')
      await expect(photo).toBeVisible({ timeout: 15_000 })
      expect(await photo.evaluate((i: HTMLImageElement) => i.naturalWidth)).toBeGreaterThan(0)
      expect([who, theme, await overflow(page)]).toEqual([who, theme, 0])
    }
    await card.getByRole('link', { name: /First snow/ }).click()
    await page.waitForURL(new RegExp(`/entries/${entryId}$`), { timeout: 10_000 })
    await browserCtx.close()
  }
  await ctx.dispose()
})

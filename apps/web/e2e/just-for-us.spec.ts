/**
 * E2E: "Just for us" entries, on a narrow phone. Sam publishes an entry only for those who can
 * edit the diary: Grandma, who views it, finds nothing in her Feed, in the diary or at the
 * entry's address. Shared with everyone, it is news to her, comments and all. Made private
 * again while she has it open, it goes from her screen when she comes back to the tab.
 */

import { test, expect, request as playwrightRequest, type Browser, type Page } from '@playwright/test'
import { confirmEmail } from './email'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'
const TITLE = 'A hard day'

const overflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)

async function openSignedIn(browser: Browser, email: string, landsOn: RegExp) {
  const context = await browser.newContext({ viewport: { width: 360, height: 740 } })
  const page = await context.newPage()
  page.on('dialog', (dialog) => dialog.accept())
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(landsOn, { timeout: 15_000 })
  return page
}

test('an entry just for us stays out of the family’s sight until it is shared', async ({ browser }) => {
  test.setTimeout(120_000)
  const stamp = Date.now()
  const emails = { sam: `e2e-us-sam-${stamp}@example.com`, grandma: `e2e-us-grandma-${stamp}@example.com` }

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
  const sam = await register(emails.sam, 'Sam')
  const grandma = await register(emails.grandma, 'Grandma Jo')
  await confirmEmail(emails.grandma)
  const { id: diaryId } = await post('/v1/diaries', sam, { name: 'Family Diary', timezone: 'UTC' })
  const { token } = await post(`/v1/diaries/${diaryId}/invitations`, sam, { email: emails.grandma, role: 'viewer' })
  await post(`/v1/invitations/${token}/accept`, grandma)
  const { id: entryId } = await post(`/v1/diaries/${diaryId}/entries`, sam, {
    entry_date: '2026-05-16', title: TITLE, body_markdown: 'We did not sleep.',
  })

  // 1. Sam publishes it just for those who can edit.
  const sPage = await openSignedIn(browser, emails.sam, /\/diaries$/)
  await sPage.goto(`/entries/${entryId}`)
  await expect(sPage.getByRole('button', { name: 'Publish', exact: true })).toBeVisible()
  await sPage.getByLabel('Just for us').check()
  await expect(sPage.getByText('Only you and the people who can edit this diary will see it.')).toBeVisible()
  await sPage.getByRole('button', { name: 'Publish just for us' }).click()
  await expect(sPage.locator('.status-badge')).toHaveText('Just for us')
  expect(await overflow(sPage)).toBe(0)
  await sPage.getByLabel('Write a comment').fill('Tomorrow will be better')
  await sPage.getByRole('button', { name: 'Send' }).click()
  await expect(sPage.getByRole('listitem').filter({ hasText: 'Tomorrow will be better' })).toBeVisible()

  // 2. Grandma finds nothing, wherever she looks.
  const gPage = await openSignedIn(browser, emails.grandma, /\/feed$/)
  await expect(gPage.getByText('No entries yet. New ones will show up here.')).toBeVisible()
  await gPage.goto(`/diaries/${diaryId}`)
  await expect(gPage.getByText('No entries shared yet.')).toBeVisible()
  await gPage.goto(`/entries/${entryId}`)
  await expect(gPage.locator('.error-message')).toBeVisible()
  await expect(gPage.getByText(TITLE)).toHaveCount(0)

  // 3. Shared with everyone, it is new to her, with what was said.
  await sPage.getByRole('button', { name: 'Who can see this: only you' }).click()
  await expect(sPage.getByText('Grandma Jo · can’t see it now')).toBeVisible()
  await sPage.getByRole('button', { name: 'Share with everyone' }).click()
  await expect(sPage.getByRole('button', { name: 'Who can see this: 2 people' })).toBeVisible()
  expect(await overflow(sPage)).toBe(0)
  await gPage.goto('/feed')
  const card = gPage.getByRole('article')
  await expect(card.getByRole('link', { name: TITLE })).toBeVisible()
  await expect(card.getByText('New', { exact: true })).toBeVisible()
  await expect(card.getByText('Just for us')).toHaveCount(0)
  await card.getByRole('link', { name: TITLE }).click()
  await expect(gPage.getByText('Tomorrow will be better')).toBeVisible()

  // 4. Private again while she has it open: gone when she comes back to the tab.
  await sPage.getByRole('button', { name: 'Make it just for us' }).click()
  await expect(sPage.locator('.status-badge')).toHaveText('Just for us')
  await gPage.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
  await expect(gPage.getByText('Entry not found.')).toBeVisible()
  await expect(gPage.getByText(TITLE)).toHaveCount(0)
  await expect(gPage.getByText('Tomorrow will be better')).toHaveCount(0)
  await gPage.goto('/feed')
  await expect(gPage.getByText('No entries yet. New ones will show up here.')).toBeVisible()
})

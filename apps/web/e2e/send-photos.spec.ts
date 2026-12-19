/**
 * E2E: send photos to another parent (tracker row 72). The owner makes a one-person link
 * from an entry's photos. Signed out, the link names the sender and the count and shows no
 * picture. The first account to open it (here, one created through the link) gets its own
 * copy in "Photos sent to you"; anyone after that is told the photos were already opened, and
 * the owner sees that the link was opened.
 *
 * Setup goes through the API; the link is read from the page, never the clipboard. The
 * copy is made by the worker, so each wait is on what the page shows.
 */

import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'
import path from 'node:path'
import fs from 'node:fs'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'
const GPS_FIXTURE = path.join(__dirname, 'fixtures/gps.jpg')

function unique(label: string): string {
  return `e2e-send-photos-${label}-${Date.now()}-${Math.floor(Math.random() * 1e6)}@example.com`
}

async function signIn(page: Page, email: string) {
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/diaries/, { timeout: 10_000 })
}

async function register(page: Page, email: string, next: string) {
  await page.goto(`/register?next=${encodeURIComponent(next)}`)
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.getByRole('checkbox').check() // the AI agreement, required (row 112)
  await page.click('button[type=submit]')
}

test('send photos: one person gets them, signed in first', async ({ browser, page }) => {
  // The owner, a diary, an entry and one photo on it (Free allows one per entry).
  const ownerEmail = unique('owner')
  const ctx = await playwrightRequest.newContext()
  const reg = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email: ownerEmail, password, display_name: 'Andrew' } })
  expect(reg.ok()).toBeTruthy()
  const headers = { Authorization: `Bearer ${((await reg.json()) as { access_token: string }).access_token}` }
  const diary = await ctx.post(`${API}/v1/diaries`, { headers, data: { name: 'Family Diary', timezone: 'UTC' } })
  const { id: diaryId } = (await diary.json()) as { id: string }
  const entryRes = await ctx.post(`${API}/v1/diaries/${diaryId}/entries`, {
    headers,
    data: { entry_date: new Date().toISOString().slice(0, 10), title: 'Park day', body_markdown: 'At the park.' },
  })
  const { id: entryId } = (await entryRes.json()) as { id: string }
  const upload = await ctx.post(`${API}/v1/photos`, {
    headers: { ...headers, 'Content-Type': 'image/jpeg' },
    data: fs.readFileSync(GPS_FIXTURE),
  })
  expect(upload.ok()).toBeTruthy()
  const { id: photoId } = (await upload.json()) as { id: string }
  const attach = await ctx.post(`${API}/v1/entries/${entryId}/photos`, { headers, data: { photo_id: photoId } })
  expect(attach.ok()).toBeTruthy()
  await ctx.dispose()

  // 1. The owner sends the photo and reads the link off the page.
  await signIn(page, ownerEmail)
  await page.goto(`/entries/${entryId}`)
  await page.getByRole('button', { name: 'Send photos' }).click()
  await page.getByRole('checkbox', { name: 'Photo 1' }).check() // nothing is ticked to start
  await page.getByRole('button', { name: 'Make link' }).click()
  const linkBox = page.getByLabel('Link')
  await expect(linkBox).toHaveValue(/\/s\//)
  const link = new URL(await linkBox.inputValue())
  const sharePath = link.pathname
  await expect(page.getByText('Not opened yet')).toBeVisible()

  // 2. Signed out: who sent how many, and sign in. No picture.
  const guest = await browser.newContext()
  const guestPage = await guest.newPage()
  const landing = await guestPage.goto(sharePath)
  expect(landing?.headers()['x-robots-tag']).toBe('noindex, nofollow')
  expect(landing?.headers()['referrer-policy']).toBe('no-referrer')
  await expect(guestPage.getByText(
    "Andrew sent you 1 photo. To see it, please sign in. We keep children's photos private.",
  )).toBeVisible()
  await expect(guestPage.locator('img')).toHaveCount(0)

  // 3. Create an account through the link: back on the link, then in Photos sent to you.
  const jane = unique('jane')
  await guestPage.getByRole('link', { name: 'Create an account' }).click()
  await guestPage.waitForURL(/\/register/)
  await register(guestPage, jane, sharePath)
  await guestPage.waitForURL(/\/shared/, { timeout: 15_000 })
  await expect(guestPage.getByText('From Andrew')).toBeVisible()
  await expect(guestPage.getByRole('button', { name: 'Download' })).toBeVisible({ timeout: 30_000 })
  await expect(guestPage.getByRole('img', { name: 'Photo from Andrew' })).toBeVisible({ timeout: 15_000 })
  await guest.close()

  // 4. A third person, signed in, is told the photos were already opened.
  const late = await browser.newContext()
  const latePage = await late.newPage()
  await register(latePage, unique('late'), sharePath)
  await expect(latePage.getByText('These photos were already opened.')).toBeVisible({ timeout: 15_000 })
  await late.close()

  // 5. The owner sees that the link was opened.
  await page.reload()
  await expect(page.getByText(/^Opened/)).toBeVisible()
})

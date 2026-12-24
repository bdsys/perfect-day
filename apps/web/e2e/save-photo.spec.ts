/**
 * E2E: Save in the full-screen photo view. Grandma, who can only view the diary, opens a
 * photo on her phone and saves it: the file is named after the day and carries no location,
 * though the parent's original does. The parent's own save is just as clean.
 *
 * This browser is not an iPhone, so Save downloads; the share sheet is covered by
 * SavePhotoButton.test.tsx.
 */

import fs from 'node:fs'
import path from 'node:path'
import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'
import { confirmEmail } from './email'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'
const original = fs.readFileSync(path.join(__dirname, 'fixtures/gps.jpg'))

async function signIn(page: Page, email: string) {
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/(feed|diaries)$/, { timeout: 15_000 })
}

async function save(page: Page, entryId: string) {
  await page.goto(`/entries/${entryId}`)
  await page.locator('.photo-grid img').first().click()
  const viewer = page.getByRole('dialog', { name: 'Photo' })
  await expect(viewer.locator('img')).toBeVisible({ timeout: 15_000 })
  const button = viewer.getByRole('button', { name: 'Save' })
  await expect(button).toBeInViewport({ ratio: 1 })
  const [download] = await Promise.all([page.waitForEvent('download'), button.click()])
  await expect(viewer).toBeVisible() // saving doesn't close the photo
  return { name: download.suggestedFilename(), bytes: fs.readFileSync(await download.path()) }
}

test('save a photo: a clean copy, for the viewer and the parent', async ({ browser }) => {
  expect(original.includes('Exif')).toBe(true) // the fixture's location is in here
  const stamp = Date.now()
  const ownerEmail = `e2e-save-owner-${stamp}@example.com`
  const momEmail = `e2e-save-mom-${stamp}@example.com`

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
  await confirmEmail(momEmail) // an invite needs a confirmed email (row 127)
  const { id: diaryId } = await post('/v1/diaries', owner, { name: 'Family Diary', timezone: 'UTC' })
  const { token: invite } = await post(`/v1/diaries/${diaryId}/invitations`, owner, { email: momEmail, role: 'viewer' })
  await post(`/v1/invitations/${invite}/accept`, mom)
  const { id: entryId } = await post(`/v1/diaries/${diaryId}/entries`, owner, {
    entry_date: '2026-05-16', title: 'Swings at the park', body_markdown: 'We spent the morning at the park.',
  })
  const upload = await ctx.post(`${API}/v1/photos`, {
    headers: { ...owner, 'Content-Type': 'image/jpeg' }, data: original,
  })
  if (!upload.ok()) throw new Error(`Upload: ${upload.status()} ${await upload.text()}`)
  const { id: photoId } = (await upload.json()) as { id: string }
  await post(`/v1/entries/${entryId}/photos`, owner, { photo_id: photoId })
  await post(`/v1/entries/${entryId}/publish`, owner)
  await ctx.dispose()

  for (const email of [momEmail, ownerEmail]) {
    const person = await browser.newContext({ viewport: { width: 360, height: 740 } })
    const page = await person.newPage()
    await signIn(page, email)
    const saved = await save(page, entryId)
    expect(saved.name).toBe('photo-2026-05-16.jpg')
    expect(saved.bytes.subarray(0, 3).toString('hex')).toBe('ffd8ff')
    expect(saved.bytes.includes('Exif')).toBe(false)
    await person.close()
  }
})

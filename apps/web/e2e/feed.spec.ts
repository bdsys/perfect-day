/**
 * E2E: the Feed and where signing in lands (row 121). The owner publishes an entry with a
 * photo. Mom, who only has diaries shared with her, lands on the Feed and sees the story
 * and the photo; the count she had is gone on her next page. The owner lands on Diaries.
 * Neither page scrolls sideways on a narrow phone, in light or dark. Once the owner removes
 * her, her Feed explains sharing instead. Photos added to an entry she has seen are new to her.
 */

import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'
import { confirmEmail } from './email'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'
const PHONE = { width: 360, height: 740 }

async function signIn(page: Page, email: string) {
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
}

/** How far the page is wider than the screen; 0 when nothing sticks out. */
const overflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)

test('the Feed: family lands on it, the count clears, removal empties it', async ({ browser }) => {
  const stamp = Date.now()
  const ownerEmail = `e2e-feed-owner-${stamp}@example.com`
  const momEmail = `e2e-feed-mom-${stamp}@example.com`

  // Owner, diary, a published entry with a photo, and Mom in the diary, through the API.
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
  // Plus lifts the free plan's cap of one photo per entry: step 5 adds two more.
  execFileSync(
    'docker',
    ['compose', '-f', 'docker-compose.yml', '-f', 'docker-compose.test.yml', 'exec', '-T',
      'postgres', 'psql', '-U', 'perfectday', '-d', 'perfectday_test', '-v', 'ON_ERROR_STOP=1',
      '-c', `UPDATE users SET subscription_tier = 'plus' WHERE email = '${ownerEmail}'`],
    { cwd: path.resolve(__dirname, '../../..'), stdio: 'pipe' },
  )
  await confirmEmail(momEmail) // an invite needs a confirmed email (row 127)
  const { id: diaryId } = await post('/v1/diaries', owner, { name: 'Family Diary', timezone: 'UTC' })
  const { token: invite } = await post(`/v1/diaries/${diaryId}/invitations`, owner, { email: momEmail, role: 'viewer' })
  await post(`/v1/invitations/${invite}/accept`, mom)
  const { id: entryId } = await post(`/v1/diaries/${diaryId}/entries`, owner, {
    entry_date: '2026-05-16', title: 'Swings at the park', body_markdown: 'We spent the morning at the park.',
  })
  const upload = await ctx.post(`${API}/v1/photos`, {
    headers: { ...owner, 'Content-Type': 'image/jpeg' },
    data: fs.readFileSync(path.join(__dirname, 'fixtures/sample.jpg')),
  })
  if (!upload.ok()) throw new Error(`Upload: ${upload.status()} ${await upload.text()}`)
  const { id: photoId } = (await upload.json()) as { id: string }
  await post(`/v1/entries/${entryId}/photos`, owner, { photo_id: photoId })
  await post(`/v1/entries/${entryId}/publish`, owner)

  // 1. Mom lands on the Feed, with the story and the photo.
  const momCtx = await browser.newContext({ viewport: PHONE })
  const momPage = await momCtx.newPage()
  await signIn(momPage, momEmail)
  await momPage.waitForURL(/\/feed$/, { timeout: 15_000 })
  const card = momPage.getByRole('article')
  await expect(card).toHaveCount(1)
  await expect(card.getByText('We spent the morning at the park.')).toBeVisible()
  await expect(card.getByText('New', { exact: true })).toBeVisible()
  const photo = card.getByRole('button', { name: 'Swings at the park, photo 1 of 1' }).locator('img')
  await expect(photo).toBeVisible({ timeout: 15_000 })
  expect(await photo.evaluate((i: HTMLImageElement) => i.naturalWidth)).toBeGreaterThan(0)

  // 2. She has seen it: no count on her next page, and her diaries say what she can do.
  await momPage.getByRole('navigation').getByRole('link', { name: 'Diaries' }).click()
  await momPage.waitForURL(/\/diaries$/)
  const shared = momPage.getByRole('region', { name: 'Shared with you' })
  await expect(shared.getByText('Shared by Sam')).toBeVisible()
  await expect(shared.getByText('Can view')).toBeVisible()
  await expect(shared.getByText(/new entr/)).toHaveCount(0)
  await expect(momPage.getByRole('link', { name: 'Feed', exact: true })).toBeVisible()
  await expect(momPage.getByRole('heading', { name: 'Your diaries' })).toHaveCount(0)

  // 3. Another entry while she is away: counted on the header, and on the diary.
  const { id: second } = await post(`/v1/diaries/${diaryId}/entries`, owner, {
    entry_date: '2026-05-10', title: 'An older day', body_markdown: 'Published later.',
  })
  await post(`/v1/entries/${second}/publish`, owner)
  await momPage.reload()
  await expect(momPage.getByRole('link', { name: 'Feed, 1 new' })).toBeVisible({ timeout: 10_000 })
  await expect(shared.getByText('1 new entry')).toBeVisible()

  // 4. Nothing sticks out on a narrow phone, in light or dark.
  for (const theme of ['light', 'dark']) {
    const r = await ctx.patch(`${API}/v1/auth/me`, { headers: mom, data: { theme } })
    if (!r.ok()) throw new Error(`Theme: ${r.status()} ${await r.text()}`)
    for (const [url, ready] of [['/diaries', 'Shared by Sam'], ['/feed', 'An older day']]) {
      await momPage.goto(url)
      await expect(momPage.getByText(ready)).toBeVisible({ timeout: 10_000 })
      await expect(momPage.locator('html')).toHaveAttribute('data-theme', theme)
      expect([url, theme, await overflow(momPage)]).toEqual([url, theme, 0])
    }
  }
  // The one published last is on top, although its day is earlier.
  await expect(momPage.getByRole('article').first()).toContainText('An older day')

  // 5. Two more photos on the first entry, which she has already seen: one piece of news, on
  // the header, on the diary and on the card, which is back on top. Seeing it clears it.
  const cleared = momPage.waitForResponse((r) => r.url().endsWith('/v1/feed/seen') && r.ok())
  await momPage.goto('/feed')
  await cleared
  for (let i = 0; i < 2; i++) {
    const more = await ctx.post(`${API}/v1/photos`, {
      headers: { ...owner, 'Content-Type': 'image/jpeg' },
      // Another file each time: the same one again would be the photo already there.
      data: Buffer.concat([fs.readFileSync(path.join(__dirname, 'fixtures/sample.jpg')), Buffer.from(`${i}`)]),
    })
    if (!more.ok()) throw new Error(`Upload: ${more.status()} ${await more.text()}`)
    const { id } = (await more.json()) as { id: string }
    await post(`/v1/entries/${entryId}/photos`, owner, { photo_id: id })
  }
  await momPage.goto('/diaries')
  await expect(momPage.getByRole('link', { name: 'Feed, 1 new' })).toBeVisible({ timeout: 10_000 })
  await expect(shared.getByText('2 new photos')).toBeVisible()
  await expect(shared.getByText(/new entr/)).toHaveCount(0)
  expect(await overflow(momPage)).toBe(0)
  const seenAgain = momPage.waitForResponse((r) => r.url().endsWith('/v1/feed/seen') && r.ok())
  await momPage.goto('/feed')
  const top = momPage.getByRole('article').first()
  await expect(top).toContainText('Swings at the park')
  await expect(top.getByText('2 new photos')).toBeVisible()
  expect(await overflow(momPage)).toBe(0)
  await seenAgain
  await momPage.goto('/diaries')
  await expect(shared.getByText('Shared by Sam')).toBeVisible({ timeout: 10_000 })
  await expect(shared.getByText(/new photo/)).toHaveCount(0)

  // 6. The owner lands on Diaries, and the logo leads there too.
  const ownerCtx = await browser.newContext({ viewport: PHONE })
  const ownerPage = await ownerCtx.newPage()
  await signIn(ownerPage, ownerEmail)
  await ownerPage.waitForURL(/\/diaries$/, { timeout: 15_000 })
  await expect(ownerPage.getByText('You own this · Shared with 1 of 10 people')).toBeVisible({ timeout: 10_000 })
  await ownerPage.goto('/feed')
  await expect(ownerPage.getByRole('link', { name: 'Share Family Diary' })).toBeVisible({ timeout: 10_000 })
  expect(await overflow(ownerPage)).toBe(0)
  await ownerPage.getByRole('link', { name: 'Perfect Day' }).click()
  await ownerPage.waitForURL(/\/diaries$/, { timeout: 10_000 })

  // 7. Removed from the diary: her Feed explains sharing, and shows nothing of it.
  const me = (await (await ctx.get(`${API}/v1/auth/me`, { headers: mom })).json()) as { id: string }
  const removed = await ctx.delete(`${API}/v1/diaries/${diaryId}/permissions/${me.id}`, { headers: owner })
  if (!removed.ok()) throw new Error(`Remove: ${removed.status()} ${await removed.text()}`)
  await momPage.goto('/feed')
  await expect(momPage.getByText('Diaries shared with you show up here')).toBeVisible({ timeout: 10_000 })
  await expect(momPage.getByRole('article')).toHaveCount(0)
  expect(await overflow(momPage)).toBe(0)

  await momCtx.close()
  await ownerCtx.close()
  await ctx.dispose()
})

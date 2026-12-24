/**
 * E2E: reviewing the waiting drafts in one sitting, on a phone: oldest day first, in full.
 * The owner publishes one; one that changed meanwhile isn't published until the new
 * words are shown; one goes to the trash and back; one is edited on its own page, which
 * returns to the list. Then "All caught up". The page doesn't scroll sideways, light or dark.
 */

import fs from 'node:fs'
import path from 'node:path'
import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'

const overflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)

test('review drafts: read, publish, refuse a changed one, trash and undo, edit and return', async ({ browser }) => {
  const email = `e2e-review-${Date.now()}@example.com`
  const ctx = await playwrightRequest.newContext()
  async function call(method: 'post' | 'patch' | 'get', url: string, headers: Record<string, string>, data?: unknown) {
    const r = await ctx[method](`${API}${url}`, { headers, data })
    if (!r.ok()) throw new Error(`${method} ${url}: ${r.status()} ${await r.text()}`)
    return await r.json()
  }
  const { access_token } = await call('post', '/v1/auth/register', {}, { ai_agreement: true, email, password, display_name: 'Sam' })
  const owner = { Authorization: `Bearer ${access_token}` }
  const { id: diaryId } = await call('post', '/v1/diaries', owner, { name: 'Family Diary', timezone: 'UTC' })
  const make = async (entry_date: string, title: string, body_markdown: string): Promise<string> =>
    (await call('post', `/v1/diaries/${diaryId}/entries`, owner, { entry_date, title, body_markdown })).id
  const pool = await make('2026-05-18', 'Pool day', 'We swam all afternoon.')
  const park = await make('2026-05-16', 'Park day', 'We spent the morning at the park.')
  const zoo = await make('2026-05-17', 'Zoo day', 'We saw the otters.')
  const upload = await ctx.post(`${API}/v1/photos`, {
    headers: { ...owner, 'Content-Type': 'image/jpeg' },
    data: fs.readFileSync(path.join(__dirname, 'fixtures/sample.jpg')),
  })
  const { id: photoId } = (await upload.json()) as { id: string }
  await call('post', `/v1/entries/${park}/photos`, owner, { photo_id: photoId })

  const page = await (await browser.newContext({ viewport: { width: 360, height: 740 } })).newPage()
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/diaries$/, { timeout: 15_000 })
  await page.goto(`/diaries/${diaryId}`)
  await page.getByRole('button', { name: 'Draft', exact: true }).click()
  await page.getByRole('link', { name: 'Review them' }).click()
  await page.waitForURL(/\/review$/)

  // 1. Oldest day first, in full, with the photo and who will see it.
  const cards = page.getByRole('article')
  await expect(cards.getByRole('heading', { level: 2 })).toHaveText(['Park day', 'Zoo day', 'Pool day'])
  await expect(cards.first().getByText('We spent the morning at the park.')).toBeVisible()
  await expect(cards.first().getByText('Only you can see this.')).toBeVisible()
  await expect(cards.first().getByRole('button', { name: 'Photo 1 of 1' }).locator('img')).toBeVisible({ timeout: 15_000 })
  for (const colorScheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme })
    expect(await overflow(page)).toBeLessThanOrEqual(0)
  }

  // 2. Publish the first.
  await page.locator(`#draft-${park}`).getByRole('button', { name: 'Publish' }).click()
  await expect(page.locator(`#draft-${park}`)).toContainText('Published: Park day')

  // 3. The second changed since it was loaded: not published, the new words are shown.
  await call('patch', `/v1/entries/${zoo}`, owner, { body_markdown: 'We saw the otters and a bear.' })
  await page.locator(`#draft-${zoo}`).getByRole('button', { name: 'Publish' }).click()
  await expect(page.locator(`#draft-${zoo}`)).toContainText('We saw the otters and a bear.')
  expect((await call('get', `/v1/entries/${zoo}`, owner)).status).toBe('draft')

  // 4. To the trash and back.
  await page.locator(`#draft-${zoo}`).getByRole('button', { name: 'Not this one' }).click()
  await page.locator(`#draft-${zoo}`).getByRole('button', { name: 'Undo' }).click()
  await expect(page.locator(`#draft-${zoo}`)).toContainText('We saw the otters and a bear.')

  // 5. Edit opens the form, and Save comes back to the list.
  await page.locator(`#draft-${pool}`).getByRole('link', { name: 'Edit' }).click()
  await page.fill('#entry-body', 'We swam until dinner.')
  await page.getByRole('button', { name: 'Save' }).click()
  await page.waitForURL(new RegExp(`/diaries/${diaryId}/review`))
  await expect(page.locator(`#draft-${pool}`)).toContainText('We swam until dinner.')

  // 6. The rest, then all caught up.
  for (const id of [zoo, pool]) {
    await page.locator(`#draft-${id}`).getByRole('button', { name: 'Publish' }).click()
    await expect(page.locator(`#draft-${id}`)).toContainText('Published:')
  }
  await expect(page.getByText('All caught up. No drafts are waiting.')).toBeVisible()
  const { entries } = await call('get', `/v1/diaries/${diaryId}/drafts`, owner)
  expect(entries).toEqual([])
  await ctx.dispose()
})

/**
 * E2E: a photo you already have is not stored again (docs/superpowers/specs/
 * 2026-12-27-skip-photos-you-have-design.md). A phone-sized screen, as most picks are made on one.
 */
import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const FIXTURE = fs.readFileSync(path.join(__dirname, 'fixtures/sample.jpg'))
const password = 'Password1!'

function sql(statement: string) {
  execFileSync(
    'docker',
    ['compose', '-f', 'docker-compose.yml', '-f', 'docker-compose.test.yml', 'exec', '-T',
      'postgres', 'psql', '-U', 'perfectday', '-d', 'perfectday_test', '-v', 'ON_ERROR_STOP=1',
      '-c', statement],
    { cwd: path.resolve(__dirname, '../../..'), stdio: 'pipe' },
  )
}

test.use({ viewport: { width: 360, height: 740 } })

/** Bytes after a JPEG's end marker are ignored, so each name is a photo of its own. */
const pick = (name: string) => ({
  name, mimeType: 'image/jpeg', buffer: Buffer.concat([FIXTURE, Buffer.from(name)]),
})
const row = (page: Page, name: string) => page.getByRole('listitem').filter({ hasText: name })
const overflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)

async function signUp(page: Page, name: string) {
  const ctx = await playwrightRequest.newContext()
  const email = `e2e-skip-${name}-${Date.now()}@example.com`
  const reg = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email, password } })
  expect(reg.ok()).toBe(true)
  const { access_token } = (await reg.json()) as { access_token: string }
  const headers = { Authorization: `Bearer ${access_token}` }
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/diaries/, { timeout: 15_000 })
  return { ctx, headers, email }
}

test('the tab closes halfway, the same photos are picked again, and none is there twice', async ({ page }) => {
  const { ctx } = await signUp(page, 'library')
  const grid = page.locator('li[data-photo-id]')
  const choose = page.locator('input[type=file]')
  await page.goto('/photos')
  await choose.setInputFiles(['one.jpg', 'two.jpg'].map(pick))
  await expect(grid).toHaveCount(2, { timeout: 30_000 })

  await page.reload() // what the page knew about the first pick is gone
  await expect(grid).toHaveCount(2, { timeout: 15_000 })
  await choose.setInputFiles(['one.jpg', 'two.jpg', 'three.jpg'].map(pick))
  for (const name of ['one.jpg', 'two.jpg']) {
    await expect(row(page, name).getByText('Already in your library', { exact: true })).toBeVisible({ timeout: 30_000 })
  }
  await expect(row(page, 'three.jpg').getByText('Added', { exact: true })).toBeVisible({ timeout: 30_000 })
  await expect(grid).toHaveCount(3)
  expect(await overflow(page)).toBe(0)

  // Deleted, and picked again: the person gets their photo back, not a note.
  for (let left = 2; left >= 0; left--) {
    page.once('dialog', (d) => void d.accept())
    await page.getByRole('button', { name: 'Delete photo' }).first().click()
    await expect(grid).toHaveCount(left)
  }
  await page.reload()
  await choose.setInputFiles(pick('one.jpg'))
  await expect(row(page, 'one.jpg').getByText('Added', { exact: true })).toBeVisible({ timeout: 30_000 })
  await expect(grid).toHaveCount(1)
  await ctx.dispose()
})

test('on an entry: a photo you have is added to it once, and the row says which', async ({ page }) => {
  const { ctx, headers, email } = await signUp(page, 'entry')
  const post = async (url: string, data: unknown) => {
    const r = await ctx.post(`${API}${url}`, { headers, data })
    if (!r.ok()) throw new Error(`${url}: ${r.status()} ${await r.text()}`)
    return (await r.json()) as { id: string }
  }
  const { id: diaryId } = await post('/v1/diaries', { name: 'Family Diary', timezone: 'UTC' })
  const { id: entryId } = await post(`/v1/diaries/${diaryId}/entries`, {
    entry_date: new Date().toISOString().slice(0, 10), title: 'Park day', body_markdown: 'At the park.',
  })
  const upload = await ctx.post(`${API}/v1/photos`, {
    headers: { ...headers, 'Content-Type': 'image/jpeg' }, data: pick('mine.jpg').buffer,
  })
  expect(upload.status()).toBe(201)

  // Free takes one photo per entry and then closes the panel; Plus keeps it open.
  sql(`UPDATE users SET subscription_tier = 'plus' WHERE email = '${email}'`)

  await page.goto(`/entries/${entryId}`)
  await page.getByRole('button', { name: /add photos/i }).click()
  const choose = page.locator('input[type="file"][multiple]')
  const onEntry = page.locator('section').filter({ hasText: /^photos/i }).locator('ul.photo-grid li')
  await choose.setInputFiles(pick('mine.jpg'))
  await expect(page.getByText('Already in your library. Added to this entry.')).toBeVisible({ timeout: 30_000 })
  await expect(onEntry).toHaveCount(1)
  await choose.setInputFiles(pick('mine.jpg'))
  await expect(page.getByText('Already on this entry', { exact: true })).toBeVisible({ timeout: 30_000 })
  await expect(onEntry).toHaveCount(1)
  expect(await overflow(page)).toBe(0)
  const library = await ctx.get(`${API}/v1/photos`, { headers })
  expect(await library.json()).toHaveLength(1)
  await ctx.dispose()
})

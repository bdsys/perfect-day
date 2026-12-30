/**
 * E2E: tidying the Photos page (row 156, step two), on a phone: photos on no entry, a date for
 * several, details in full screen, and the order on an entry. In a zone behind UTC.
 */

import fs from 'node:fs'
import path from 'node:path'
import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'
const FILE = fs.readFileSync(path.join(__dirname, 'fixtures/gps.jpg'))

const overflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
const tile = (page: Page, id: string) => page.locator(`li[data-photo-id="${id}"] button`)
const button = (page: Page, name: string | RegExp) => page.getByRole('button', { name, exact: typeof name === 'string' })

test.use({ viewport: { width: 375, height: 740 }, hasTouch: true, timezoneId: 'America/Los_Angeles' })

test('filters, a date for several, and details', async ({ page }) => {
  const email = `e2e-photo-dates-${Date.now()}@example.com`
  const ctx = await playwrightRequest.newContext()
  const reg = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email, password, display_name: 'Sam' } })
  const headers = { Authorization: `Bearer ${((await reg.json()) as { access_token: string }).access_token}` }
  async function send<T>(method: string, to: string, data?: object | Buffer): Promise<T> {
    const type: Record<string, string> = Buffer.isBuffer(data) ? { 'Content-Type': 'image/jpeg' } : {}
    const r = await ctx.fetch(`${API}${to}`, { method, headers: { ...headers, ...type }, data })
    if (!r.ok()) throw new Error(`${to}: ${r.status()} ${await r.text()}`)
    return (r.status() === 204 ? undefined : await r.json()) as T
  }
  const { id: diary } = await send<{ id: string }>('POST', '/v1/diaries', { name: 'Snow Diary', timezone: 'America/Los_Angeles' })
  const { id: zoo } = await send<{ id: string }>('POST', `/v1/diaries/${diary}/entries`, {
    entry_date: '2026-12-14', title: 'Day at the zoo', body_markdown: 'Bears.',
  })
  const ids: string[] = []
  for (let i = 0; i < 4; i++) {
    ids.push((await send<{ id: string }>('POST', '/v1/photos', Buffer.concat([FILE, Buffer.from(`d${i}`)]))).id)
  }
  const [a, b, c, d] = ids
  await send('POST', '/v1/photos/date', { photo_ids: [a, b, c, d], day: '2026-12-14', time: '20:30', time_zone: 'America/Los_Angeles' })
  await send('POST', `/v1/entries/${zoo}/photos`, { photo_id: a })

  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/diaries/, { timeout: 15_000 })
  await page.goto('/photos')

  // Half past eight in the evening here is the next day in UTC: still the 14th.
  await expect(page.locator('.photo-day')).toHaveCount(1)
  await expect(page.locator('.photo-day')).toHaveAttribute('aria-label', /December 14/)
  await button(page, 'Not on an entry (3)').click()
  await expect(page.locator('li[data-photo-id]')).toHaveCount(3)
  await expect(tile(page, a)).toHaveCount(0)
  expect(await overflow(page)).toBe(0)

  await button(page, 'Select').click()
  for (const id of [b, c]) await tile(page, id).click()
  await button(page, 'Change date').click()
  await page.getByLabel('Day', { exact: true }).fill('2010-06-03')
  expect(await overflow(page)).toBe(0)
  await button(page, 'Change 2 dates').click()
  await expect(page.getByRole('status')).toHaveText('Moved 2 photos to Thursday, June 3, 2010.')
  await expect(page.locator('.photo-day').last()).toHaveAttribute('aria-label', /June 3, 2010/)
  await expect(page.locator('.photo-day').last().locator('li')).toHaveCount(2)

  // In full screen: what it is on, another day, and its own date back.
  await button(page, /^All$/).click()
  await tile(page, a).click()
  await button(page, 'Details').click()
  const panel = page.getByRole('group', { name: 'Details' })
  await expect(panel.getByRole('link', { name: 'Day at the zoo' })).toHaveAttribute('href', `/entries/${zoo}`)
  await expect(panel).toBeInViewport({ ratio: 1 })
  await panel.getByRole('button', { name: 'Change date' }).click()
  await page.getByLabel('Day', { exact: true }).press('ArrowRight') // moves in the box, not to the next photo
  await page.getByLabel('Day', { exact: true }).fill('2012-08-05')
  await panel.getByRole('group').getByRole('button', { name: 'Change date' }).click()
  await expect(panel.getByRole('status')).toHaveText('Moved to Sunday, August 5, 2012.')
  await expect(panel).toContainText('You changed this date.')
  await expect(panel).toContainText('8:30')
  const { photos } = await send<{ photos: { id: string; taken_at: string }[] }>('GET', `/v1/entries/${zoo}`)
  expect(new Date(photos[0].taken_at).toISOString()).toBe('2012-08-06T03:30:00.000Z')
  await panel.getByRole('button', { name: 'Change date' }).click()
  await button(page, 'Use the photo’s own date').click()
  await expect(panel.getByRole('status')).toHaveText('The photo has its own date again.')
  await expect(panel).not.toContainText('You changed this date.')
  await page.keyboard.press('Escape')
  await expect(panel).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toHaveCount(0)
})

/**
 * E2E: downloading ticked photos (row 156, step two): the originals in one zip file, which the
 * browser fetches by itself, and one photo as a file of its own.
 */

import fs from 'node:fs'
import path from 'node:path'
import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'
const FILE = fs.readFileSync(path.join(__dirname, 'fixtures/gps.jpg'))

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })

test.use({ viewport: { width: 320, height: 740 }, hasTouch: true, timezoneId: 'America/Los_Angeles' })

test('ticked photos as a zip file, and one by itself', async ({ page }) => {
  const email = `e2e-photo-download-${Date.now()}@example.com`
  const ctx = await playwrightRequest.newContext()
  const reg = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email, password, display_name: 'Sam' } })
  const headers = { Authorization: `Bearer ${((await reg.json()) as { access_token: string }).access_token}` }
  const ids: string[] = []
  for (let i = 0; i < 3; i++) {
    const r = await ctx.post(`${API}/v1/photos`, { headers: { ...headers, 'Content-Type': 'image/jpeg' }, data: Buffer.concat([FILE, Buffer.from(`z${i}`)]) })
    ids.push(((await r.json()) as { id: string }).id)
  }
  const dated = await ctx.post(`${API}/v1/photos/date`, {
    headers, data: { photo_ids: ids, day: '2026-12-14', time: '20:30', time_zone: 'America/Los_Angeles' },
  })
  expect(dated.ok()).toBe(true)

  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/diaries/, { timeout: 15_000 })
  await page.goto('/photos')
  const tile = (id: string) => page.locator(`li[data-photo-id="${id}"] button`)

  await button(page, 'Select').click()
  await tile(ids[0]).click()
  await tile(ids[1]).click()
  await button(page, 'Download').click()
  await expect(page.getByText('These are your original files. Many say where and when they were taken.')).toBeVisible()
  await expect(button(page, 'Download 2 photos')).toBeInViewport({ ratio: 1 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0)
  const [zip] = await Promise.all([page.waitForEvent('download'), button(page, 'Download 2 photos').click()])
  expect(zip.suggestedFilename()).toMatch(/^Perfect Day photos \d{4}-\d\d-\d\d\.zip$/)
  const body = fs.readFileSync(await zip.path())
  // Named by the evening here, not the next day in UTC; the files are as they were uploaded.
  for (const name of ['2026-12-14 20.30.00.jpg', '2026-12-14 20.30.00 (2).jpg']) expect(body.includes(name)).toBe(true)
  for (const end of ['z0', 'z1']) expect(body.includes(Buffer.concat([FILE, Buffer.from(end)]))).toBe(true)
  expect(body.includes(Buffer.concat([FILE, Buffer.from('z2')]))).toBe(false)
  await expect(page.getByRole('status')).toHaveText('Your zip file is on its way: look in your downloads.')
  expect(page.url()).toMatch(/\/photos$/)

  // A ticket that isn't good any more: the page stays, and says so.
  await page.route('**/v1/photos/download', async (r) => {
    if (r.request().method() !== 'POST') return r.continue()
    await r.fulfill({ response: await r.fetch(), json: { ticket: 'used' } })
  })
  await button(page, 'Select').click()
  await tile(ids[0]).click()
  await tile(ids[1]).click()
  await button(page, 'Download').click()
  await button(page, 'Download 2 photos').click()
  await expect(page.locator('.photo-lib-bar').getByRole('alert')).toHaveText('The download didn’t start. Tick the photos and try again.')
  expect(page.url()).toMatch(/\/photos$/)

  await button(page, 'Select').click()
  await tile(ids[2]).click()
  await button(page, 'Download').click()
  const [one] = await Promise.all([page.waitForEvent('download'), button(page, 'Download photo').click()])
  expect(one.suggestedFilename()).toBe('photo-2026-12-14.jpg')
  expect(fs.readFileSync(await one.path()).equals(Buffer.concat([FILE, Buffer.from('z2')]))).toBe(true)
})

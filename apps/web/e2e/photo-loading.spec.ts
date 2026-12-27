/**
 * E2E: a big photo library on a phone loads only the pictures near the screen, a few at a
 * time, and the rest as you scroll. All API calls are mocked.
 */

import { test, expect } from '@playwright/test'
import { AGREED_AT } from './agreed'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==',
  'base64',
)
const json = (body: unknown) => ({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })
const COUNT = 160
const photos = Array.from({ length: COUNT }, (_, i) => ({
  id: `p${i}`, mime_type: 'image/png', bytes: 70, taken_at: null, lat: null, lon: null, source: 'upload',
  finalized_at: '2026-11-12T10:01:00Z', created_at: '2026-11-12T10:01:00Z', deleted_at: null, has_thumbnail: true,
}))

test.use({ viewport: { width: 360, height: 800 } })

test('160 photos: the first screens load, a few at a time, and the last one when you get there', async ({ page }) => {
  const asked: string[] = []
  let open = 0
  let most = 0
  await page.route(`${API}/v1/**`, (r) => r.fulfill(json([])))
  await page.route(`${API}/v1/auth/refresh`, (r) => r.fulfill(json({ access_token: 't' })))
  await page.route(`${API}/v1/auth/me`, (r) =>
    r.fulfill(json({ ai_agreed_at: AGREED_AT, id: 'u', email: 'p@example.com', display_name: null })))
  await page.route(`${API}/v1/photos`, (r) => r.fulfill(json(photos)))
  await page.route(`${API}/v1/photos/*?kind=*`, async (r) => {
    asked.push(new URL(r.request().url()).pathname.split('/').pop()!)
    most = Math.max(most, ++open)
    await new Promise((done) => setTimeout(done, 50))
    open--
    await r.fulfill({ status: 200, contentType: 'image/png', body: PNG })
  })

  await page.goto('/photos')
  const grid = page.locator('ul.photo-grid')
  await expect(grid.locator('li')).toHaveCount(COUNT)
  await expect(grid.locator('li').first().locator('img')).toBeVisible()
  // Every picture on the screen, and the ones just below it, but nowhere near all of them.
  await expect(grid.locator('li').nth(5).locator('img')).toBeVisible()
  await page.waitForTimeout(1000)
  const atFirst = asked.length
  expect(atFirst).toBeGreaterThanOrEqual(6)
  expect(atFirst).toBeLessThan(40)
  expect(most).toBeLessThanOrEqual(6)

  // The empty boxes hold their place, so the page is its full height from the start.
  await grid.locator('li').last().scrollIntoViewIfNeeded()
  await expect(grid.locator('li').last().locator('img')).toBeVisible()
  expect(asked).toContain(`p${COUNT - 1}`)
  // What was jumped over was never asked for.
  expect(asked.length).toBeLessThan(80)
  expect(most).toBeLessThanOrEqual(6)
})

test('Ctrl+P on a big library waits for the pictures further down', async ({ page }) => {
  await page.route(`${API}/v1/**`, (r) => r.fulfill(json([])))
  await page.route(`${API}/v1/auth/refresh`, (r) => r.fulfill(json({ access_token: 't' })))
  await page.route(`${API}/v1/auth/me`, (r) =>
    r.fulfill(json({ ai_agreed_at: AGREED_AT, id: 'u', email: 'p@example.com', display_name: null })))
  await page.route(`${API}/v1/photos`, (r) => r.fulfill(json(photos)))
  await page.route(`${API}/v1/photos/*?kind=*`, (r) => r.fulfill({ status: 200, contentType: 'image/png', body: PNG }))
  // How many pictures were on the page when it was printed.
  await page.addInitScript(() => {
    const w = window as unknown as { printed: number[] }
    w.printed = []
    window.print = () => { w.printed.push(document.querySelectorAll('ul.photo-grid img').length) }
  })

  await page.goto('/photos')
  await expect(page.locator('ul.photo-grid li').first().locator('img')).toBeVisible()
  expect(await page.locator('ul.photo-grid img').count()).toBeLessThan(COUNT)
  await page.keyboard.press('Control+p')
  await expect.poll(() => page.evaluate(() => (window as unknown as { printed: number[] }).printed), { timeout: 15_000 })
    .toEqual([COUNT])
})

/**
 * E2E: the header with the logo (row 157) fits on one line at every phone width, also with the
 * widest counts there are. All API calls are mocked.
 */

import { test, expect } from '@playwright/test'
import { AGREED_AT } from './agreed'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const json = (body: unknown) => ({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })

for (const width of [320, 344, 360, 375, 390, 1280]) {
  test(`the header fits at ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 740 })
    await page.route(`${API}/v1/**`, (r) => r.fulfill(json([])))
    await page.route(`${API}/v1/auth/refresh`, (r) => r.fulfill(json({ access_token: 't' })))
    await page.route(`${API}/v1/auth/me`, (r) =>
      r.fulfill(json({ ai_agreed_at: AGREED_AT, id: 'u', email: 'p@example.com', display_name: null })))
    await page.route(`${API}/v1/feed/summary`, (r) =>
      r.fulfill(json({ new_entries: 40, new_notices: 40, waiting_photos: 40, home: '/diaries', own_diaries: 1 })))
    await page.goto('/photos')
    const nav = page.locator('.app-header')
    const brand = nav.getByRole('link', { name: 'Perfect Day', exact: true })
    await expect(brand.locator('svg')).toBeVisible()
    const feed = nav.getByRole('link', { name: 'Feed, 40 new' })
    await expect(feed).toBeVisible()

    const boxes = await Promise.all(
      [brand, feed, nav.getByRole('link', { name: 'Diaries' }), nav.getByRole('button', { name: /^Notices/ }), nav.getByRole('button', { name: /^Account menu/ })]
        .map(async (l) => (await l.boundingBox())!),
    )
    for (let i = 1; i < boxes.length; i++) expect(boxes[i].x).toBeGreaterThanOrEqual(boxes[i - 1].x + boxes[i - 1].width)
    expect(boxes.at(-1)!.x + boxes.at(-1)!.width).toBeLessThanOrEqual(width)
    // One line: the bar under it on the Photos page counts on this height.
    expect((await nav.boundingBox())!.height).toBeLessThanOrEqual(57)
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0)
  })
}

/**
 * E2E: with the browser's text made larger, the header still fits (row 157). In a file of its
 * own, because the text size is set when the browser starts. All API calls are mocked.
 */

import { test, expect } from '@playwright/test'
import { AGREED_AT } from './agreed'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const json = (body: unknown) => ({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })

test.use({ launchOptions: { args: ['--blink-settings=defaultFontSize=24'] } })

for (const width of [320, 390, 414, 600]) {
  test(`the header fits at ${width} px with text one and a half times as large`, async ({ page }) => {
    await page.setViewportSize({ width, height: 740 })
    await page.route(`${API}/v1/**`, (r) => r.fulfill(json([])))
    await page.route(`${API}/v1/auth/refresh`, (r) => r.fulfill(json({ access_token: 't' })))
    await page.route(`${API}/v1/auth/me`, (r) =>
      r.fulfill(json({ ai_agreed_at: AGREED_AT, id: 'u', email: 'p@example.com', display_name: null })))
    await page.route(`${API}/v1/feed/summary`, (r) =>
      r.fulfill(json({ new_entries: 40, new_notices: 40, waiting_photos: 40, home: '/diaries', own_diaries: 1 })))
    await page.goto('/photos')
    expect(await page.evaluate(() => getComputedStyle(document.documentElement).fontSize)).toBe('24px')
    const brand = page.locator('.app-header').getByRole('link', { name: 'Perfect Day', exact: true })
    const feed = page.locator('.app-header').getByRole('link', { name: 'Feed, 40 new' })
    await expect(feed).toBeVisible()
    await expect(brand.locator('svg')).toBeVisible()
    // What is drawn, not the box: the name can stick out of its box.
    const drawn = await brand.evaluate((el) => {
      const name = document.createRange()
      name.selectNodeContents(el)
      const clip = el.querySelector('.app-header-name')
      return clip && clip.getBoundingClientRect().width <= 1 ? el.querySelector('svg')!.getBoundingClientRect().right : name.getBoundingClientRect().right
    })
    expect((await feed.boundingBox())!.x).toBeGreaterThanOrEqual(drawn)
    const account = (await page.locator('.avatar-btn').boundingBox())!
    expect(account.x + account.width).toBeLessThanOrEqual(width)
  })
}

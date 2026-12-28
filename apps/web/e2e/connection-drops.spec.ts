/**
 * E2E (row 143): the connection drops while the app loads. Someone signed in is told so, never
 * sent to the sign-in page, and the page opens by itself once the server answers. All API
 * calls are mocked.
 */

import { test, expect } from '@playwright/test'
import { AGREED_AT } from './agreed'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const json = (body: unknown, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) })

test.use({ viewport: { width: 360, height: 800 } })

test('a dropped connection is not a sign-out; the server saying so is', async ({ page }) => {
  let answer: 'nothing' | 'signed in' | 'signed out' = 'nothing'
  await page.route(`${API}/v1/**`, (r) => r.fulfill(json([])))
  await page.route(`${API}/v1/auth/me`, (r) =>
    r.fulfill(json({ ai_agreed_at: AGREED_AT, id: 'u', email: 'p@example.com', display_name: null })))
  await page.route(`${API}/v1/auth/refresh`, (r) =>
    answer === 'nothing' ? r.abort('internetdisconnected')
      : answer === 'signed in' ? r.fulfill(json({ access_token: 't' }))
      : r.fulfill(json({ error: { code: 'http_error', message: 'unauthorized' } }, 401)))

  await page.goto('/photos')
  const notice = page.getByText("We can't reach Perfect Day right now.")
  await expect(notice).toBeVisible()
  await page.waitForTimeout(1500)
  await expect(page).toHaveURL(/\/photos$/)

  answer = 'signed in'
  await expect(notice).toBeHidden({ timeout: 15_000 })
  await expect(page).toHaveURL(/\/photos$/)

  answer = 'signed out'
  await page.reload()
  await page.waitForURL(/\/login/)
})

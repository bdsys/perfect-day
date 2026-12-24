/**
 * E2E: phone notices, as far as a test browser goes (it has no push service, and the test
 * server no key). The server's "it's possible" is made up here; real delivery is checked by
 * the API's own tests. What is checked: the manifest and the service worker as they are
 * served, nothing shown without a key, and the invitation and the switch on a narrow phone.
 */
import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'
import { confirmEmail } from './email'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'
const IPHONE =
  'Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Mobile/15E148 Safari/604.1'

const overflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)

test('the manifest and the service worker are served', async ({ page, request }) => {
  await page.goto('/login')
  const href = await page.locator('head link[rel="manifest"]').getAttribute('href')
  const manifest = await (await request.get(new URL(href!, page.url()).href)).json()
  expect(manifest.display).toBe('standalone')
  for (const icon of manifest.icons) {
    expect((await request.get(new URL(icon.src, page.url()).href)).headers()['content-type']).toBe('image/png')
  }
  const worker = await request.get(new URL('/sw.js', page.url()).href)
  expect(worker.headers()['content-type']).toContain('javascript')
  expect(worker.headers()['cache-control']).toBe('no-store')
})

test('the invitation and the switch', async ({ browser }) => {
  const stamp = Date.now()
  const gran = `e2e-push-gran-${stamp}@example.com`
  const ctx = await playwrightRequest.newContext()
  async function post(url: string, headers: Record<string, string>, data?: unknown) {
    const r = await ctx.post(`${API}${url}`, { headers, data })
    if (!r.ok()) throw new Error(`POST ${url}: ${r.status()} ${await r.text()}`)
    return (r.status() === 204 ? {} : await r.json()) as Record<string, string>
  }
  async function register(email: string) {
    const { access_token } = await post('/v1/auth/register', {}, { ai_agreement: true, email, password, display_name: 'Pat' })
    return { Authorization: `Bearer ${access_token}` }
  }
  const owner = await register(`e2e-push-owner-${stamp}@example.com`)
  const member = await register(gran)
  await confirmEmail(gran)
  const { id: diary } = await post('/v1/diaries', owner, { name: 'Family Diary', timezone: 'UTC' })
  const { token } = await post(`/v1/diaries/${diary}/invitations`, owner, { email: gran, role: 'viewer' })
  await post(`/v1/invitations/${token}/accept`, member)

  for (const colorScheme of ['light', 'dark'] as const) {
    const context = await browser.newContext({ viewport: { width: 360, height: 740 }, colorScheme, userAgent: IPHONE })
    // An iPhone's browser has no push outside the Home Screen.
    await context.addInitScript(() => {
      delete (window as unknown as Record<string, unknown>).PushManager
    })
    const page = await context.newPage()
    await page.goto('/login')
    await page.fill('#email', gran)
    await page.fill('#password', password)
    const asked = page.waitForResponse((r) => r.url().endsWith('/v1/auth/me/push') && r.request().method() === 'GET')
    await page.click('button[type=submit]')
    await expect(page).toHaveURL(/\/feed$/)
    expect(await (await asked).json()).toEqual({ available: false, public_key: null })
    const heading = page.getByRole('heading', { name: 'Get a notice on this phone when there’s a new entry' })
    await expect(heading).toHaveCount(0)

    await page.route('**/v1/auth/me/push', (route) => route.fulfill({
      json: { available: true, public_key: 'AQID' },
      headers: {
        'access-control-allow-origin': new URL(page.url()).origin,
        'access-control-allow-credentials': 'true',
      },
    }))
    await page.reload()
    await expect(heading).toBeVisible()
    await expect(page.getByText('Add to Home Screen, then Add')).toBeVisible()
    expect(await overflow(page)).toBe(0)

    await page.goto('/profile')
    await expect(page.getByRole('switch', { name: 'New entries, on this phone' })).toBeDisabled()
    expect(await overflow(page)).toBe(0)

    await page.goto('/feed')
    await page.getByRole('button', { name: 'Not now' }).click()
    await page.reload()
    await expect(page.getByText('No entries yet.')).toBeVisible()
    await expect(heading).toHaveCount(0)
    await context.close()
  }
})

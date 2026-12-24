/**
 * E2E: the public home page (tracker row 35). A visitor reads it, also without JavaScript and
 * on a narrow phone, in light and dark; someone signed in goes to their diaries and never
 * sees it flash by on a later visit.
 */

import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'
const HEADLINE = 'Your best days, automatically recorded and sharable to your closest family and friends'
const headline = (page: Page) => page.getByRole('heading', { level: 1, name: HEADLINE })

test('a visitor reads the page and can start an account or sign in', async ({ page, request }) => {
  const raw = await (await request.get('/')).text()
  expect(raw).toContain(HEADLINE)
  expect(raw).toContain('href="/privacy"')

  await page.goto('/')
  await expect(headline(page)).toBeVisible()
  await expect(page.getByText('Loading…')).toBeHidden()
  await page.getByRole('link', { name: 'Create an account' }).click()
  await page.waitForURL(/\/register$/)
  await page.goBack()
  await page.getByRole('main').getByRole('link', { name: 'Sign in' }).click()
  await page.waitForURL(/\/login$/)

  await page.goto('/')
  await page.getByRole('link', { name: 'See the plans' }).click()
  await expect(page.getByRole('heading', { name: 'Plans' })).toBeVisible()
  await expect(page.getByRole('link', { name: '← Diaries' })).toHaveCount(0)
})

for (const path of ['/login', '/register']) {
  test(`the logo on ${path} leads to the home page`, async ({ page }, info) => {
    await page.setViewportSize({ width: 390, height: 800 })
    await page.goto(path)
    const logo = page.getByRole('link', { name: 'Perfect Day', exact: true })
    await expect(logo).toBeVisible()
    await page.screenshot({ path: info.outputPath(`logo${path.replace('/', '-')}.png`) })
    await logo.click()
    await expect(headline(page)).toBeVisible()
    expect(new URL(page.url()).pathname).toBe('/')
  })
}

test('it reads without JavaScript', async ({ browser }) => {
  const page = await (await browser.newContext({ javaScriptEnabled: false })).newPage()
  await page.goto('/')
  await expect(headline(page)).toBeVisible()
  await expect(page.getByText('Loading…')).toBeHidden()
  await expect(page.getByRole('link', { name: 'Create an account' })).toBeVisible()
  await page.context().close()
})

for (const colorScheme of ['light', 'dark'] as const) {
  for (const width of [320, 390, 1280]) {
    test(`it fits a ${width} px screen in ${colorScheme}`, async ({ browser }, info) => {
      const page = await (await browser.newContext({ colorScheme, viewport: { width, height: 800 } })).newPage()
      await page.goto('/')
      await expect(headline(page)).toBeVisible()
      const sizes = await page.evaluate(() => [document.documentElement.scrollWidth, window.innerWidth])
      expect(sizes[0]).toBeLessThanOrEqual(sizes[1])
      const bg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor)
      expect(bg).toBe(colorScheme === 'dark' ? 'rgb(18, 18, 20)' : 'rgb(250, 250, 248)')
      await page.screenshot({ path: info.outputPath(`home-${colorScheme}-${width}.png`), fullPage: true })
      await page.context().close()
    })
  }
}

test('signed in, it leads to the diaries, and a later visit never shows the public page', async ({ page }) => {
  const ctx = await playwrightRequest.newContext()
  const email = `e2e-home-${Date.now()}@example.com`
  const res = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email, password } })
  expect(res.ok()).toBe(true)
  await ctx.dispose()

  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/diaries/, { timeout: 10_000 })
  await page.goto('/')
  await page.waitForURL(/\/diaries/, { timeout: 10_000 })

  // Hold the answer to "who is signed in", so the page before it can be looked at.
  let answer = () => {}
  const held = new Promise<void>((r) => { answer = r })
  await page.route('**/v1/auth/refresh', async (route) => { await held; await route.continue() })
  await page.goto('/')
  await expect(page.getByText('Loading…')).toBeVisible()
  await expect(page.getByText(HEADLINE)).toBeHidden()
  answer()
  await page.waitForURL(/\/diaries/, { timeout: 10_000 })

  // The sign-in ends: the public page comes back.
  await page.unrouteAll({ behavior: 'wait' })
  await page.context().clearCookies()
  await page.goto('/')
  await expect(headline(page)).toBeVisible({ timeout: 10_000 })
})

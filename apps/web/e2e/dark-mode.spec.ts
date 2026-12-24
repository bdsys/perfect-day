/**
 * E2E: light and dark (row 73). A signed-in person's choice changes the page without a
 * reload, survives a reload, signing out and a different browser; a saved dark choice is
 * there before anything is drawn; a guest has their own choice, which is never sent.
 */

import { test, expect, request as playwrightRequest, type Page, type Request } from '@playwright/test'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'
const DARK_BG = 'rgb(18, 18, 20)' // --bg in the dark set
const LIGHT_BG = 'rgb(250, 250, 248)'

async function register(tag: string): Promise<{ email: string; token: string }> {
  const ctx = await playwrightRequest.newContext()
  const email = `e2e-dark-${tag}-${Date.now()}@example.com`
  const res = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email, password, display_name: 'Pat' } })
  if (!res.ok()) throw new Error(`Register failed: ${res.status()} ${await res.text()}`)
  const { access_token: token } = (await res.json()) as { access_token: string }
  await ctx.dispose()
  return { email, token }
}

async function signIn(page: Page, email: string) {
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/diaries/, { timeout: 10_000 })
}

const html = (page: Page) => page.locator('html')
const background = (page: Page) => page.evaluate(() => getComputedStyle(document.body).backgroundColor)

/** Note the theme at the moment <body> appears: nothing can be drawn before that. */
async function recordThemeAtFirstPaint(page: Page) {
  await page.addInitScript(() => {
    const w = window as unknown as { themeAtBody?: string | null }
    new MutationObserver((_, o) => {
      if (!document.body) return
      w.themeAtBody = document.documentElement.getAttribute('data-theme')
      o.disconnect()
    }).observe(document, { childList: true, subtree: true })
  })
}
const themeAtBody = (page: Page) => page.evaluate(() => (window as unknown as { themeAtBody?: string | null }).themeAtBody)

/**
 * Next.js loads the pages behind visible links ahead of time, at a moment of its own choosing
 * (the footer's link to /ai, on every page): the page itself, then the scripts it needs.
 */
function isNextPreload(r: Request): boolean {
  const url = new URL(r.url())
  return r.method() === 'GET' && url.origin === new URL(r.frame().url()).origin
    && (r.headers()['next-router-prefetch'] !== undefined || (url.pathname.startsWith('/_next/static/') && url.search === ''))
}

test.describe('Dark mode', () => {
  test('a signed-in choice: no reload, survives reload, sign-out and another browser', async ({ browser, page }) => {
    const { email } = await register('account')
    await recordThemeAtFirstPaint(page)
    await signIn(page, email)
    await page.goto('/profile')
    const group = page.getByRole('radiogroup', { name: 'Appearance' })
    await expect(group.getByLabel('Match my device')).toBeChecked()
    await expect(html(page)).toHaveAttribute('data-theme', 'light')

    await page.evaluate(() => { (window as unknown as { stayed: boolean }).stayed = true })
    const saved = page.waitForResponse((r) => r.url().endsWith('/v1/auth/me') && r.request().method() === 'PATCH')
    await group.getByLabel('Dark', { exact: true }).click()
    await expect(html(page)).toHaveAttribute('data-theme', 'dark')
    expect((await saved).ok()).toBe(true)
    expect(await background(page)).toBe(DARK_BG)
    expect(await page.evaluate(() => (window as unknown as { stayed?: boolean }).stayed)).toBe(true)

    await page.reload()
    await expect(group.getByLabel('Dark', { exact: true })).toBeChecked()
    expect(await themeAtBody(page)).toBe('dark')

    await page.getByRole('button', { name: 'Account menu' }).click()
    await page.getByRole('menuitem', { name: 'Sign out' }).click()
    await page.waitForURL(/\/login/)
    await expect(page.locator('#email')).toBeVisible()
    await expect(html(page)).toHaveAttribute('data-theme', 'dark')

    const other = await browser.newContext()
    const second = await other.newPage()
    await second.goto('/login')
    await expect(html(second)).toHaveAttribute('data-theme', 'light')
    await signIn(second, email)
    await expect(html(second)).toHaveAttribute('data-theme', 'dark')
    expect(await background(second)).toBe(DARK_BG)
    await other.close()
  })

  test('Match my device follows the device, before and after the page is drawn', async ({ browser }) => {
    const ctx = await browser.newContext({ colorScheme: 'dark' })
    const page = await ctx.newPage()
    await recordThemeAtFirstPaint(page)
    await page.goto('/login')
    expect(await themeAtBody(page)).toBe('dark')
    expect(await background(page)).toBe(DARK_BG)
    await page.emulateMedia({ colorScheme: 'light' })
    await expect(html(page)).toHaveAttribute('data-theme', 'light')
    expect(await background(page)).toBe(LIGHT_BG)
    await ctx.close()
  })

  test('a guest has their own choice, kept in their browser and never sent', async ({ browser }) => {
    const { token } = await register('guest')
    const headers = { Authorization: `Bearer ${token}` }
    const api = await playwrightRequest.newContext()
    const diary = await api.post(`${API}/v1/diaries`, { headers, data: { name: 'Family Diary', timezone: 'UTC' } })
    const { id: diaryId } = (await diary.json()) as { id: string }
    const day = new Date(Date.now() + 10 * 86_400_000).toISOString().slice(0, 10)
    const list = await api.post(`${API}/v1/diaries/${diaryId}/wish-lists`, { headers, data: { title: 'Birthday', list_date: day } })
    if (!list.ok()) throw new Error(`Wish list failed: ${list.status()} ${await list.text()}`)
    const { id: listId } = (await list.json()) as { id: string }
    const pub = await api.post(`${API}/v1/wish-lists/${listId}/publish`, { headers })
    if (!pub.ok()) throw new Error(`Publish failed: ${pub.status()} ${await pub.text()}`)
    const detail = await api.get(`${API}/v1/wish-lists/${listId}`, { headers })
    const { link } = (await detail.json()) as { link: { path: string } }
    await api.dispose()

    const ctx = await browser.newContext()
    const page = await ctx.newPage()
    await recordThemeAtFirstPaint(page)
    await page.goto(link.path)
    await expect(page.getByText('Birthday').first()).toBeVisible()
    const group = page.getByRole('radiogroup', { name: 'Appearance' })
    await expect(group).toBeVisible()

    const sent: string[] = []
    page.on('request', (r) => {
      if (!isNextPreload(r)) sent.push(`${r.method()} ${r.url()} ${r.postData() ?? ''}`)
    })
    await group.getByLabel('Dark', { exact: true }).click()
    await expect(html(page)).toHaveAttribute('data-theme', 'dark')
    expect(await background(page)).toBe(DARK_BG)
    await page.waitForTimeout(500) // long enough for a request to have started
    expect(sent).toEqual([])
    expect((await ctx.cookies()).map((c) => c.name)).not.toContain('pd-theme')

    await page.reload()
    expect(await themeAtBody(page)).toBe('dark')
    await expect(group.getByLabel('Dark', { exact: true })).toBeChecked()

    // A link that no longer works keeps the choice and the control.
    await page.goto('/p/not-a-real-link')
    await expect(html(page)).toHaveAttribute('data-theme', 'dark')
    await expect(group).toBeVisible()
    await ctx.close()
  })

  test('the theme stays when something changes the page before React starts', async ({ browser }) => {
    const ctx = await browser.newContext()
    const page = await ctx.newPage()
    await page.addInitScript(() => {
      localStorage.setItem('pd-theme', 'dark')
      new MutationObserver((_, o) => {
        if (!document.body) return
        o.disconnect()
        // What a browser extension or a translator does. React then builds <html> again,
        // which drops attributes it doesn't know: the mark shows that it did.
        document.documentElement.setAttribute('data-mark', 'before')
        document.body.prepend(document.createElement('div'))
      }).observe(document, { childList: true, subtree: true })
    })
    // /plans shows no Google button and no choice, so only ThemeWatcher is at work.
    for (const path of ['/plans', '/p/not-a-real-link', '/no-such-page']) {
      await page.goto(path)
      await expect(html(page)).not.toHaveAttribute('data-mark', 'before')
      await expect(html(page)).toHaveAttribute('data-theme', 'dark')
      expect(await background(page)).toBe(DARK_BG)
    }
    await ctx.close()
  })

  test('the choices fit a 360px phone', async ({ browser }) => {
    const { email } = await register('phone')
    const ctx = await browser.newContext({ viewport: { width: 360, height: 740 } })
    const page = await ctx.newPage()
    await signIn(page, email)
    await page.goto('/profile')
    await expect(page.getByRole('radiogroup', { name: 'Appearance' })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0)
    await ctx.close()
  })
})

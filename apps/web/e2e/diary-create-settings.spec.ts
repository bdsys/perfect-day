import { test, expect, request as playwrightRequest } from '@playwright/test'
import { AGREED_AT } from './agreed'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'

// Free tier allows only 1 diary per user, so each test that creates a diary
// needs its own freshly-registered user — sharing one across tests would make
// later diary creations hit the tier limit depending on run order.
async function registerUser(): Promise<{ email: string; token: string }> {
  const ctx = await playwrightRequest.newContext()
  const email = `e2e-diary-settings-${Date.now()}-${Math.random().toString(36).slice(2)}@example.com`

  const regResp = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email, password } })
  if (!regResp.ok()) throw new Error(`Register failed: ${regResp.status()} ${await regResp.text()}`)
  const { access_token: token } = await regResp.json() as { access_token: string }

  await ctx.dispose()
  return { email, token }
}

async function mockAuthAndGo(
  page: import('@playwright/test').Page,
  url: string,
  { token, email }: { token: string; email: string },
) {
  await page.route(`${API}/v1/auth/refresh`, (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ access_token: token }),
    }),
  )

  await page.route(`${API}/v1/auth/me`, (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ ai_agreed_at: AGREED_AT, id: 'test-user', email, display_name: null }),
    }),
  )

  await page.goto(url)
}

test.describe('Diary create → settings round-trip', () => {
  test('creates a diary via /diaries/new and lands on the diary detail', async ({ page }) => {
    const user = await registerUser()
    await mockAuthAndGo(page, '/diaries/new', user)

    // Fill in the form
    await page.getByLabel('Name', { exact: true }).fill("Emma's diary")
    await page.getByRole('button', { name: 'My child' }).click()
    await page.getByLabel(/their name/i).fill('Emma')
    await page.getByLabel(/tone/i).fill('warm, narrative')

    // Submit
    await page.getByRole('button', { name: 'Create diary' }).click()

    // Should land on the diary detail page
    await page.waitForURL(/\/diaries\/[^/]+$/, { timeout: 15_000 })
    await expect(page.getByRole('heading', { name: /Emma's diary/i })).toBeVisible()
  })

  test('a birth date puts the child’s age on entries, and clearing it takes it away', async ({ page }) => {
    const user = await registerUser()
    await page.setViewportSize({ width: 360, height: 740 })
    await mockAuthAndGo(page, '/diaries/new', user)
    await page.getByLabel('Name', { exact: true }).fill('Swings')
    await expect(page.getByLabel(/their birth date/i)).toHaveCount(0)
    await page.getByRole('button', { name: 'My child' }).click()
    await page.getByLabel(/their birth date/i).fill('2023-03-14')
    await page.getByRole('button', { name: 'Create diary' }).click()
    await page.waitForURL(/\/diaries\/(?!new)[^/]+$/, { timeout: 15_000 })
    const diaryId = new URL(page.url()).pathname.split('/').pop()

    const ctx = await playwrightRequest.newContext()
    const made = await ctx.post(`${API}/v1/diaries/${diaryId}/entries`, {
      headers: { Authorization: `Bearer ${user.token}` },
      data: { entry_date: '2026-05-16', title: 'At the park', body_markdown: 'We went to the park.' },
    })
    if (!made.ok()) throw new Error(`Create entry failed: ${made.status()} ${await made.text()}`)
    const { id: entryId } = (await made.json()) as { id: string }
    await ctx.dispose()

    await page.goto(`/entries/${entryId}`)
    await expect(page.getByText(/2026 · 3 years, 2 months$/)).toBeVisible({ timeout: 10_000 })
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth),
    ).toBe(0)

    await page.goto(`/diaries/${diaryId}/settings`)
    await expect(page.getByLabel(/their birth date/i)).toHaveValue('2023-03-14')
    await page.getByLabel(/their birth date/i).fill('')
    await page.getByRole('button', { name: 'Save changes' }).click()
    await page.waitForURL(`**/diaries/${diaryId}`, { timeout: 10_000 })
    await page.goto(`/entries/${entryId}`)
    await expect(page.getByRole('heading', { name: 'At the park' })).toBeVisible({ timeout: 10_000 })
    await expect(page.getByText(/3 years/)).toHaveCount(0)
  })

  test('settings page pre-fills form and saves changes', async ({ page }) => {
    const user = await registerUser()

    // Create a diary first via API
    const ctx = await playwrightRequest.newContext()
    const headers = { 'Content-Type': 'application/json', Authorization: `Bearer ${user.token}` }
    const diaryResp = await ctx.post(`${API}/v1/diaries`, {
      headers,
      data: {
        name: 'Settings Test Diary',
        timezone: 'UTC',
        subject_relation: 'child',
        subject_name: 'Leo',
        tone_hint: 'warm, narrative',
      },
    })
    if (!diaryResp.ok()) throw new Error(`Create diary failed: ${diaryResp.status()} ${await diaryResp.text()}`)
    const { id: diaryId } = await diaryResp.json() as { id: string }
    await ctx.dispose()

    await mockAuthAndGo(page, `/diaries/${diaryId}/settings`, user)
    await page.waitForURL(`**/diaries/${diaryId}/settings`, { timeout: 10_000 })

    // Form should be pre-filled
    await expect(page.getByLabel('Name', { exact: true })).toHaveValue('Settings Test Diary')
    await expect(page.getByLabel(/their name/i)).toHaveValue('Leo')
    await expect(page.getByLabel(/tone/i)).toHaveValue('warm, narrative')
    await expect(page.getByRole('button', { name: 'My child' })).toHaveClass(/btn-primary/)

    // Change the tone and save
    await page.getByLabel(/tone/i).fill('nostalgic and warm')
    await page.getByRole('button', { name: 'Save changes' }).click()

    // Should redirect back to diary detail
    await page.waitForURL(`**/diaries/${diaryId}`, { timeout: 10_000 })

    // Re-open settings and verify the change persisted
    await page.getByRole('link', { name: 'Settings' }).click()
    await page.waitForURL(`**/diaries/${diaryId}/settings`, { timeout: 10_000 })
    await expect(page.getByLabel(/tone/i)).toHaveValue('nostalgic and warm')
  })

  test('scan-enabled toggle is visible on settings page', async ({ page }) => {
    const user = await registerUser()

    // Create a diary via API
    const ctx = await playwrightRequest.newContext()
    const headers = { 'Content-Type': 'application/json', Authorization: `Bearer ${user.token}` }
    const diaryResp = await ctx.post(`${API}/v1/diaries`, {
      headers,
      data: { name: 'Scan Toggle Test', timezone: 'UTC' },
    })
    if (!diaryResp.ok()) throw new Error(`Create diary failed: ${diaryResp.status()} ${await diaryResp.text()}`)
    const { id: diaryId } = await diaryResp.json() as { id: string }
    await ctx.dispose()

    await mockAuthAndGo(page, `/diaries/${diaryId}/settings`, user)
    await page.waitForURL(`**/diaries/${diaryId}/settings`, { timeout: 10_000 })

    await expect(page.getByRole('checkbox', { name: /scan enabled/i })).toBeVisible()
    await expect(page.getByRole('checkbox', { name: /scan enabled/i })).toBeChecked()
  })
})

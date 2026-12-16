import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'

// Fixed credentials — beforeAll ensures the user exists before each test.
const email = 'e2e-golden-path@example.com'
const password = 'Password1!'

// A diary opens on Published (row 93), so a new draft is one tap away, under Draft.
// The button reads "Draft (N)" while there are drafts not seen yet (row 100).
async function openDrafts(page: Page) {
  await page.getByRole('button', { name: /^Draft( \(\d+\))?$/ }).click()
}

test.describe('Phase 1 golden path', () => {
  test.beforeAll(async () => {
    // Ensure the smoke user exists. Register returns 201 on first run,
    // 409/422 on subsequent runs — both are acceptable here.
    const ctx = await playwrightRequest.newContext()
    await ctx.post(`${API}/v1/auth/register`, {
      data: { ai_agreement: true, email, password },
    })
    // An account left from a run before row 112 has no agreement yet: agree (kept if already).
    const login = await ctx.post(`${API}/v1/auth/login`, { data: { email, password } })
    const { access_token } = (await login.json()) as { access_token: string }
    await ctx.post(`${API}/v1/auth/ai-agreement`, {
      headers: { Authorization: `Bearer ${access_token}` },
    })
    await ctx.dispose()
  })

  test('1. Register → land on /diaries', async ({ page }) => {
    // For this test we use the login flow (user already exists from beforeAll).
    await page.goto('/login')
    await page.fill('#email', email)
    await page.fill('#password', password)
    await page.click('button[type=submit]')
    await page.waitForURL('**/diaries', { timeout: 10_000 })
    await expect(page).toHaveURL(/\/diaries$/)
  })

  test('2. Create a diary', async ({ page }) => {
    await page.goto('/login')
    await page.fill('#email', email)
    await page.fill('#password', password)
    await page.click('button[type=submit]')
    await page.waitForURL('**/diaries', { timeout: 10_000 })

    // Only create if not already present (re-runnable). The list loads
    // asynchronously, so wait (rather than a point-in-time isVisible check,
    // which doesn't poll) for it to either appear or time out.
    const existing = page.locator('text=My Test Diary')
    const alreadyExists = await existing
      .waitFor({ state: 'visible', timeout: 5_000 })
      .then(() => true)
      .catch(() => false)
    if (!alreadyExists) {
      await page.click('text=New diary')
      await page.waitForURL('**/diaries/new', { timeout: 5_000 })
      await page.fill('#diary-name', 'My Test Diary')
      await page.getByRole('button', { name: 'Create diary' }).click()
      await page.waitForURL(/\/diaries\/[^/]+$/, { timeout: 10_000 })
    }

    await expect(page.locator('text=My Test Diary')).toBeVisible({ timeout: 5_000 })
  })

  test('3. Navigate to diary, mock Google OAuth connection visible', async ({ page }) => {
    await page.route(`${API}/v1/integrations/google/authorize**`, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ url: 'http://localhost:3000/diaries?google=connected' }),
      })
    })

    await page.goto('/login')
    await page.fill('#email', email)
    await page.fill('#password', password)
    await page.click('button[type=submit]')
    await page.waitForURL('**/diaries')

    await page.click('text=My Test Diary')
    await page.waitForURL('**/diaries/**')

    // Connect Google Calendar button should be present
    await expect(page.getByRole('button', { name: 'Connect Google Calendar' })).toBeVisible()
  })

  test('4. Manually create entry — appears on timeline', async ({ page }) => {
    await page.goto('/login')
    await page.fill('#email', email)
    await page.fill('#password', password)
    await page.click('button[type=submit]')
    await page.waitForURL('**/diaries')
    await page.click('text=My Test Diary')
    await page.waitForURL('**/diaries/**')

    const url = page.url()
    const diaryId = url.split('/diaries/')[1].split('/')[0]

    // Create an entry via the API directly
    const loginResp = await page.evaluate(
      async ({ api, email, password }) => {
        const r = await fetch(`${api}/v1/auth/login`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ email, password }),
          credentials: 'include',
        })
        return r.json()
      },
      { api: API, email, password }
    )

    await page.evaluate(
      async ({ api, token, diaryId }) => {
        await fetch(`${api}/v1/diaries/${diaryId}/entries`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${token}`,
          },
          body: JSON.stringify({
            entry_date: new Date().toISOString().slice(0, 10),
            title: 'E2E Test Entry',
            body_markdown: 'Something happened today.',
          }),
        })
      },
      { api: API, token: loginResp.access_token, diaryId }
    )

    await page.reload()
    await openDrafts(page)
    await expect(page.locator('text=E2E Test Entry').first()).toBeVisible({ timeout: 5_000 })
  })

  test('5. Open entry → edit body → Publish → status badge shows "published"', async ({ page }) => {
    await page.goto('/login')
    await page.fill('#email', email)
    await page.fill('#password', password)
    await page.click('button[type=submit]')
    await page.waitForURL('**/diaries')
    await page.click('text=My Test Diary')
    await page.waitForURL('**/diaries/**')

    await openDrafts(page)
    await page.locator('text=E2E Test Entry').first().click()
    await page.waitForURL('**/entries/**')

    await page.getByRole('button', { name: 'Edit', exact: true }).click()
    await page.fill('#entry-body', 'Edited body content.')
    await page.click('button:has-text("Save")')
    await expect(page.locator('text=Edited body content.')).toBeVisible({ timeout: 5_000 })

    await page.click('button:has-text("Publish")')
    await expect(page.locator('.status-badge')).toContainText('published', { timeout: 5_000 })
  })
})

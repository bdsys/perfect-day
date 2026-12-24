/**
 * E2E: "Generate rules with AI" on the rules page (row 26, piece 3).
 * Real API and database. The AI's answer, the sign-in and the calendar connection are
 * mocked: no test here may reach a real AI.
 */

import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'
import { AGREED_AT } from './agreed'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const REPO_ROOT = path.resolve(__dirname, '../../..')
const password = 'Password1!'
const LONG = 'x'.repeat(100)

function sql(statement: string): string {
  return execFileSync(
    'docker',
    ['compose', '-f', 'docker-compose.yml', '-f', 'docker-compose.test.yml', 'exec', '-T',
      'postgres', 'psql', '-U', 'perfectday', '-d', 'perfectday_test', '-v', 'ON_ERROR_STOP=1',
      '-qAt', '-c', statement],
    { cwd: REPO_ROOT, stdio: 'pipe' },
  ).toString().trim()
}

// One user for the whole run (the auth rate limit). Family allows four diaries; these tests make two.
const user = { email: '', token: '' }

test.beforeAll(async () => {
  const ctx = await playwrightRequest.newContext()
  user.email = `e2e-airules-${Date.now()}-${Math.random().toString(36).slice(2)}@example.com`
  const reg = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email: user.email, password } })
  if (!reg.ok()) throw new Error(`Register failed: ${reg.status()} ${await reg.text()}`)
  user.token = ((await reg.json()) as { access_token: string }).access_token
  sql(`UPDATE users SET subscription_tier = 'family' WHERE email = '${user.email}'`)
  await ctx.dispose()
})

async function newDiary(): Promise<string> {
  const ctx = await playwrightRequest.newContext()
  const r = await ctx.post(`${API}/v1/diaries`, {
    headers: { Authorization: `Bearer ${user.token}` }, data: { name: 'AI Rules Diary', timezone: 'UTC' },
  })
  if (!r.ok()) throw new Error(`Diary failed: ${r.status()} ${await r.text()}`)
  const { id } = (await r.json()) as { id: string }
  await ctx.dispose()
  return id
}

/** A published entry made from a calendar event that ended an hour ago. */
function seedPublished(diaryId: string, title: string) {
  const start = new Date(Date.now() - 2 * 3600_000).toISOString()
  const end = new Date(Date.now() - 3600_000).toISOString()
  const payload = JSON.stringify({ summary: title, visibility: 'default', start: { dateTime: start }, end: { dateTime: end } })
  const entryId = sql(
    `INSERT INTO entries (id, diary_id, entry_date, title, body_markdown, status, created_by) VALUES ` +
      `(gen_random_uuid(), '${diaryId}', CURRENT_DATE, '${title}', 'Text', 'published', 'manual') RETURNING id`,
  )
  sql(
    `INSERT INTO events (id, diary_id, entry_id, source, external_id, occurred_at, ends_at, payload) VALUES ` +
      `(gen_random_uuid(), '${diaryId}', '${entryId}', 'google_calendar', gen_random_uuid()::text, '${start}', '${end}', '${payload}')`,
  )
}

async function signIn(page: Page) {
  await page.route(`${API}/v1/auth/refresh`, (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ access_token: user.token }) }),
  )
  await page.route(`${API}/v1/auth/me`, (route) =>
    route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ ai_agreed_at: AGREED_AT, id: 'test-user', email: user.email, display_name: null }),
    }),
  )
}

const suggestion = (value: string) => ({
  name: `Events called ${value}`,
  condition: { op: 'AND', children: [{ field: 'title', op: 'equals', value }] },
  matched_count: 3,
  examples: [{ summary: value, date: '2026-12-01', location: '' }],
})

/** The AI's answer. The count of taps that asked for one. */
async function mockAnswer(page: Page, values: string[]): Promise<() => number> {
  let asked = 0
  await page.route(`${API}/v1/diaries/*/rules/suggestions`, async (route) => {
    if (route.request().method() !== 'POST') return route.continue()
    asked += 1
    await route.fulfill({
      status: 200, contentType: 'application/json',
      headers: { 'Access-Control-Allow-Origin': new URL(page.url()).origin, 'Access-Control-Allow-Credentials': 'true' },
      body: JSON.stringify({ suggestions: values.map(suggestion) }),
    })
  })
  return () => asked
}

const rulesOf = (diaryId: string) =>
  sql(`SELECT name || '|' || source FROM auto_creation_rules WHERE diary_id = '${diaryId}' ORDER BY 1`)
const button = (page: Page) => page.getByRole('button', { name: 'Generate rules with AI' })

test.describe('Generate rules with AI', () => {
  test('gray until 3 published entries; Add saves one, Skip saves nothing', async ({ page }) => {
    const diaryId = await newDiary()
    await signIn(page)
    seedPublished(diaryId, 'Swim')
    seedPublished(diaryId, 'Soccer')
    await page.goto(`/diaries/${diaryId}/rules`)
    await expect(button(page)).toBeDisabled()
    await expect(page.getByText('Publish at least 3 entries made from calendar events to use this.')).toBeVisible()

    seedPublished(diaryId, 'Piano')
    await page.reload()
    await expect(button(page)).toBeEnabled()
    const asked = await mockAnswer(page, ['Swim', 'Soccer'])
    await page.waitForTimeout(500)
    expect(asked()).toBe(0)
    expect(rulesOf(diaryId)).toBe('')

    await button(page).click()
    const dialog = page.getByRole('dialog', { name: 'Suggested rules' })
    await expect(dialog.getByText('Would have matched 3 events in the last 90 days.')).toHaveCount(2)
    await dialog.getByRole('button', { name: 'Skip Events called Soccer' }).click()
    await dialog.getByRole('button', { name: 'Add Events called Swim' }).click()
    await expect(dialog.getByText('Added', { exact: true })).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    await expect(button(page)).toBeFocused()
    expect(asked()).toBe(1)
    expect(rulesOf(diaryId)).toBe('Events called Swim|ai')

    await page.reload()
    await expect(page.getByText('Events called Swim')).toBeVisible()
    await expect(page.getByText('AI-suggested')).toBeVisible()

    // The rule form can edit it and add to it.
    await page.getByRole('button', { name: 'Edit', exact: true }).click()
    await expect(page.getByRole('button', { name: '+ Add condition' })).toBeVisible()
    await expect(page.locator('input[value="Swim"]')).toBeVisible()
  })

  test('long names fit on a phone, in light and dark', async ({ page }) => {
    const diaryId = await newDiary()
    for (const title of ['A1', 'B2', 'C3']) seedPublished(diaryId, title)
    await signIn(page)
    await page.setViewportSize({ width: 390, height: 844 })
    for (const colorScheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme })
      await page.goto(`/diaries/${diaryId}/rules`)
      await mockAnswer(page, [LONG, 'Swim', 'Soccer practice', 'Piano lesson', 'Dentist'])
      await button(page).click()
      const dialog = page.getByRole('dialog')
      await expect(dialog).toBeVisible()
      const fits = await dialog.evaluate((el) => ({
        inside: el.scrollWidth - el.clientWidth,
        page: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        right: window.innerWidth - el.getBoundingClientRect().right,
        bottom: window.innerHeight - el.getBoundingClientRect().bottom,
      }))
      expect(fits.inside).toBe(0)
      expect(fits.page).toBe(0)
      expect(fits.right).toBeGreaterThanOrEqual(0)
      expect(fits.bottom).toBeGreaterThanOrEqual(0)
      await page.screenshot({ path: test.info().outputPath(`dialog-${colorScheme}.png`) })
      await dialog.getByRole('button', { name: 'Close' }).scrollIntoViewIfNeeded()
      await dialog.getByRole('button', { name: 'Close' }).click()
      await page.screenshot({ path: test.info().outputPath(`page-${colorScheme}.png`) })
    }
  })
})

/**
 * E2E: "Always add ...?" after picking a calendar event by hand (row 26, piece 2).
 * Real API and database; the events are seeded, and only the sign-in and the calendar
 * connection are mocked.
 */

import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'
import { AGREED_AT } from './agreed'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const REPO_ROOT = path.resolve(__dirname, '../../..')
const password = 'Password1!'
const LONG = 'x'.repeat(300)

function sql(statement: string): string {
  return execFileSync(
    'docker',
    ['compose', '-f', 'docker-compose.yml', '-f', 'docker-compose.test.yml', 'exec', '-T',
      'postgres', 'psql', '-U', 'perfectday', '-d', 'perfectday_test', '-v', 'ON_ERROR_STOP=1',
      '-qAt', '-c', statement],
    { cwd: REPO_ROOT, stdio: 'pipe' },
  ).toString().trim()
}

// One user for the whole run (the auth rate limit). Family allows four diaries; these tests make three.
const user = { email: '', token: '' }

test.beforeAll(async () => {
  const ctx = await playwrightRequest.newContext()
  user.email = `e2e-always-${Date.now()}-${Math.random().toString(36).slice(2)}@example.com`
  const reg = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email: user.email, password } })
  if (!reg.ok()) throw new Error(`Register failed: ${reg.status()} ${await reg.text()}`)
  user.token = ((await reg.json()) as { access_token: string }).access_token
  sql(`UPDATE users SET subscription_tier = 'family' WHERE email = '${user.email}'`)
  await ctx.dispose()
})

async function post<T>(url: string, data: unknown): Promise<T> {
  const ctx = await playwrightRequest.newContext()
  const r = await ctx.post(`${API}${url}`, { headers: { Authorization: `Bearer ${user.token}` }, data })
  if (!r.ok()) throw new Error(`${url} failed: ${r.status()} ${await r.text()}`)
  const body = (await r.json()) as T
  await ctx.dispose()
  return body
}

const newDiary = async () => (await post<{ id: string }>('/v1/diaries', { name: 'Always Diary', timezone: 'UTC' })).id

/** An hour-long event that ended an hour ago. Its id. */
function seedEvent(diaryId: string, title: string): string {
  const start = new Date(Date.now() - 2 * 3600_000).toISOString()
  const end = new Date(Date.now() - 3600_000).toISOString()
  const payload = JSON.stringify({ summary: title, visibility: 'default', start: { dateTime: start }, end: { dateTime: end } })
  return sql(
    `INSERT INTO events (id, diary_id, source, external_id, occurred_at, ends_at, payload) VALUES ` +
      `(gen_random_uuid(), '${diaryId}', 'google_calendar', gen_random_uuid()::text, '${start}', '${end}', '${payload}') RETURNING id`,
  )
}

async function signIn(page: Page, diaryId: string) {
  await page.route(`${API}/v1/auth/refresh`, (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ access_token: user.token }) }),
  )
  await page.route(`${API}/v1/auth/me`, (route) =>
    route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ ai_agreed_at: AGREED_AT, id: 'test-user', email: user.email, display_name: null }),
    }),
  )
  await page.route(`${API}/v1/diaries/${diaryId}/scan`, (route) =>
    route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({
        can_scan: true, calendar: 'connected', scan_enabled: true, scan_interval_minutes: 60,
        last_scan_status: null, next_scan_after: null, consecutive_failures: 0,
      }),
    }),
  )
}

/** Pick the event in the calendar picker and wait for its entry page. */
async function pick(page: Page, diaryId: string, title: string) {
  seedEvent(diaryId, title)
  const listed = page.waitForResponse((r) => r.url().includes('/calendar-events'))
  await page.goto(`/diaries/${diaryId}/calendar-pick`)
  await listed
  await page.locator('.cal-chip', { hasText: title }).click()
  const answered = page.waitForResponse((r) => r.url().endsWith('/always-rule') && r.request().method() === 'GET')
  await page.locator('.cal-panel .entry-card', { hasText: title }).click()
  await page.waitForURL(/\/entries\/.*fromPick=1/)
  await answered
}

const question = (page: Page, title: string) => page.getByText(`Always add "${title}"?`, { exact: true })
const ruleCount = (diaryId: string) => sql(`SELECT count(*) FROM auto_creation_rules WHERE diary_id = '${diaryId}'`)
const sidewaysScroll = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)

test.describe('Always add', () => {
  test('Yes makes one rule, and the same title is not asked about again', async ({ page }) => {
    const diaryId = await newDiary()
    await signIn(page, diaryId)
    await pick(page, diaryId, 'Soccer practice')
    await expect(question(page, 'Soccer practice')).toBeVisible()
    await page.getByRole('button', { name: 'Yes, always' }).click()
    await expect(page.getByText('Added. You can change it on the rules page')).toBeVisible()

    await page.getByRole('link', { name: 'rules page' }).click()
    await page.waitForURL(`**/diaries/${diaryId}/rules`)
    await expect(page.getByText('Events called Soccer practice')).toBeVisible()
    await expect(page.getByText('Auto-created')).toBeVisible()
    expect(ruleCount(diaryId)).toBe('1')

    await pick(page, diaryId, 'Soccer practice')
    await expect(page.getByRole('button', { name: 'Edit', exact: true })).toBeVisible()
    await expect(page.getByText(/^Always add/)).toHaveCount(0)
    expect(ruleCount(diaryId)).toBe('1')
  })

  test('No saves nothing, and the same title is asked about again', async ({ page }) => {
    const diaryId = await newDiary()
    await signIn(page, diaryId)
    await pick(page, diaryId, 'Dentist')
    await page.getByRole('button', { name: 'No', exact: true }).click()
    await expect(question(page, 'Dentist')).toHaveCount(0)
    expect(ruleCount(diaryId)).toBe('0')

    await pick(page, diaryId, 'Dentist')
    await expect(question(page, 'Dentist')).toBeVisible()
  })

  test('a long title fits on a phone, in light and dark', async ({ page }) => {
    const diaryId = await newDiary()
    await signIn(page, diaryId)
    await page.setViewportSize({ width: 390, height: 844 })
    const { id } = await post<{ id: string }>(`/v1/diaries/${diaryId}/entries/from-event`, {
      event_id: seedEvent(diaryId, LONG),
    })
    // As on Free: the user here is on Family, for the diaries.
    await page.route(`${API}/v1/entries/${id}`, async (route) => {
      const response = await route.fetch()
      const entry = await response.json()
      await route.fulfill({ response, json: { ...entry, plan: { ...entry.plan, ai_drafts_limit: 5, ai_drafts_left: 4 } } })
    })
    for (const colorScheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme })
      await page.goto(`/entries/${id}?fromPick=1`)
      await expect(question(page, LONG)).toBeVisible()
      await expect(page.getByText('Each new entry uses 1 of your 5 AI drafts a month.')).toBeVisible()
      const box = await question(page, LONG).boundingBox()
      expect(box!.x + box!.width).toBeLessThanOrEqual(390)
      await page.screenshot({ path: `test-results/always-add-${colorScheme}.png` })
      expect(await sidewaysScroll(page)).toBe(0)
    }
    await page.getByRole('button', { name: 'Yes, always' }).click()
    await page.getByRole('link', { name: 'rules page' }).click()
    await expect(page.getByText(`Events called ${LONG}`)).toBeVisible()
    await page.screenshot({ path: 'test-results/always-add-rules.png' })
    expect(await sidewaysScroll(page)).toBe(0)
  })
})

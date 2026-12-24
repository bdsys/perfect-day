/**
 * E2E: an entry with weather shows it on its page (WeatherBadge).
 *
 * Only the weather worker writes `enrichments`, from an outside service, so the test puts
 * the row into the test database itself, as the other specs here do.
 */

import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { test, expect, request as playwrightRequest } from '@playwright/test'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const REPO_ROOT = path.resolve(__dirname, '../../..')
const password = 'Password1!'

function sql(statement: string) {
  execFileSync(
    'docker',
    ['compose', '-f', 'docker-compose.yml', '-f', 'docker-compose.test.yml', 'exec', '-T',
      'postgres', 'psql', '-U', 'perfectday', '-d', 'perfectday_test', '-v', 'ON_ERROR_STOP=1',
      '-c', statement],
    { cwd: REPO_ROOT, stdio: 'pipe' },
  )
}

const shared = { email: '', entryId: '' }

test.beforeAll(async () => {
  const ctx = await playwrightRequest.newContext()
  shared.email = `e2e-weather-${Date.now()}-${Math.random().toString(36).slice(2)}@example.com`
  const reg = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email: shared.email, password } })
  if (!reg.ok()) throw new Error(`Register failed: ${reg.status()} ${await reg.text()}`)
  const { access_token } = (await reg.json()) as { access_token: string }
  const headers = { Authorization: `Bearer ${access_token}` }
  const diary = await ctx.post(`${API}/v1/diaries`, { headers, data: { name: 'Weather Diary', timezone: 'UTC' } })
  if (!diary.ok()) throw new Error(`Diary failed: ${diary.status()} ${await diary.text()}`)
  const { id: diaryId } = (await diary.json()) as { id: string }
  const entry = await ctx.post(`${API}/v1/diaries/${diaryId}/entries`, {
    headers, data: { entry_date: '2026-05-16', title: 'A day out', body_markdown: 'We went out.' },
  })
  if (!entry.ok()) throw new Error(`Entry failed: ${entry.status()} ${await entry.text()}`)
  shared.entryId = ((await entry.json()) as { id: string }).id
  await ctx.dispose()
})

test('an entry shows its weather', async ({ page }) => {
  await page.goto('/login')
  await page.fill('#email', shared.email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/diaries/, { timeout: 10_000 })

  await page.goto(`/entries/${shared.entryId}`)
  await expect(page.getByText('We went out.')).toBeVisible({ timeout: 10_000 })
  await expect(page.getByLabel('Weather', { exact: true })).toHaveCount(0)

  sql(
    'INSERT INTO enrichments (id, entry_id, kind, payload, source, captured_for_at, fetched_at) ' +
      `VALUES (gen_random_uuid(), '${shared.entryId}', 'weather', ` +
      `'{"weathercode": 1, "temperature_min_c": 10, "temperature_max_c": 22}', 'open-meteo', '2026-05-16T12:00:00Z', now())`,
  )
  await page.reload()
  const badge = page.getByLabel('Weather', { exact: true })
  await expect(badge).toBeVisible({ timeout: 10_000 })
  // 10 to 22 °C, or 50 to 72 °F, whichever the account shows.
  await expect(badge).toContainText(/(10|50)°.*(22|72)°/)
})

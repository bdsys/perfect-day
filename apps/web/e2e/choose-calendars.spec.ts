/**
 * E2E: the Calendars card in diary settings (row 76).
 * Real API and database for the account and the diary. The list of Google calendars is
 * mocked: no test here may reach Google. The API's own part is in test_choose_calendars.py.
 */

import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'
import { AGREED_AT } from './agreed'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const LONG = 'A calendar with a very long name '.repeat(4) + 'x'.repeat(60)

async function setUp(page: Page): Promise<string> {
  const ctx = await playwrightRequest.newContext()
  const email = `e2e-calendars-${Date.now()}-${Math.random().toString(36).slice(2)}@example.com`
  const reg = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email, password: 'Password1!' } })
  if (!reg.ok()) throw new Error(`Register failed: ${reg.status()} ${await reg.text()}`)
  const token = ((await reg.json()) as { access_token: string }).access_token
  const made = await ctx.post(`${API}/v1/diaries`, {
    headers: { Authorization: `Bearer ${token}` }, data: { name: 'Calendars Diary', timezone: 'UTC' },
  })
  if (!made.ok()) throw new Error(`Diary failed: ${made.status()} ${await made.text()}`)
  const { id } = (await made.json()) as { id: string }
  await ctx.dispose()
  await page.route(`${API}/v1/auth/refresh`, (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ access_token: token }) }),
  )
  await page.route(`${API}/v1/auth/me`, (route) =>
    route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ ai_agreed_at: AGREED_AT, id: 'test-user', email, display_name: null }),
    }),
  )
  return id
}

test('tick a calendar in diary settings, at 360 px, light and dark', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 })
  const diaryId = await setUp(page)
  let on = ['primary']
  const saves: string[][] = []
  await page.route(`${API}/v1/diaries/${diaryId}/calendars`, async (route) => {
    if (route.request().method() === 'OPTIONS') return route.continue()
    if (route.request().method() === 'PUT') {
      on = (route.request().postDataJSON() as { calendar_ids: string[] }).calendar_ids
      saves.push(on)
    }
    const all = [
      { id: 'primary', name: 'sam@example.com', main: true, shared: false },
      { id: 'family', name: 'Family', main: false, shared: false },
      { id: 'long', name: LONG, main: false, shared: true },
    ]
    await route.fulfill({
      status: 200, contentType: 'application/json',
      headers: { 'Access-Control-Allow-Origin': new URL(page.url()).origin, 'Access-Control-Allow-Credentials': 'true' },
      body: JSON.stringify({
        calendar: 'connected', max: 10,
        calendars: all.map((c) => ({ ...c, selected: on.includes(c.id), problem: null })),
      }),
    })
  })

  await page.goto(`/diaries/${diaryId}/settings`)
  const card = page.getByRole('region', { name: 'Calendars' })
  await expect(card.getByRole('checkbox', { name: /sam@example.com/ })).toBeChecked()
  const family = card.getByRole('checkbox', { name: 'Family' })
  await expect(family).not.toBeChecked()

  for (const colorScheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme })
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
    expect(wide, `${colorScheme}: nothing sticks out sideways`).toBeLessThanOrEqual(0)
    await card.scrollIntoViewIfNeeded()
    await page.screenshot({ path: test.info().outputPath(`calendars-${colorScheme}.png`) })
  }

  await family.check()
  expect(saves).toEqual([])
  await card.getByRole('button', { name: 'Save calendars' }).click()
  await expect(card.getByRole('status')).toContainText('Saved.')
  expect(saves).toEqual([['primary', 'family']])
  await page.reload()
  await expect(family).toBeChecked()

  await family.uncheck()
  await expect(card.getByText(/we delete the events we read from the calendar you unticked/)).toBeVisible()
  expect(saves).toHaveLength(1)
  await card.getByRole('button', { name: 'Save calendars' }).click()
  await expect(card.getByRole('status')).toContainText('Saved.')
  expect(saves[1]).toEqual(['primary'])
  await expect(card.getByText(/we delete the events/)).toBeHidden()
})

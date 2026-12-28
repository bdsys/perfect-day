/**
 * E2E: entries suggested for special days (row 140). It is Christmas Day for these browsers
 * only: a header sets the date, which the API reads on the test stack alone (DEV_CLOCK). The
 * owner hears of Christmas Eve and Christmas Day in the bell and on the diary page, passes on
 * one, takes that back, and adds an entry for the other. The editor turns a day off for
 * themselves; a viewer sees none of it. A day ticked in Profile is suggested when it comes.
 * Nothing sticks out on a narrow phone, in light or dark.
 */

import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { test, expect, request as playwrightRequest, type Browser, type Page } from '@playwright/test'
import { confirmEmail } from './email'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const REPO_ROOT = path.resolve(__dirname, '../../..')
const password = 'Password1!'
const PHONE = { width: 360, height: 740 }
const CHRISTMAS = '2027-12-25T18:00:00Z'
const PURIM = '2027-03-23T18:00:00Z'

function sql(statement: string) {
  execFileSync(
    'docker',
    ['compose', '-f', 'docker-compose.yml', '-f', 'docker-compose.test.yml', 'exec', '-T',
      'postgres', 'psql', '-U', 'perfectday', '-d', 'perfectday_test', '-v', 'ON_ERROR_STOP=1', '-c', statement],
    { cwd: REPO_ROOT, stdio: 'pipe' },
  )
}

async function signedIn(browser: Browser, email: string, now: string): Promise<Page> {
  const context = await browser.newContext({ viewport: PHONE, extraHTTPHeaders: { 'X-Dev-Now': now } })
  const page = await context.newPage()
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/(diaries|feed)$/, { timeout: 15_000 })
  return page
}

const card = (page: Page) => page.getByRole('region', { name: 'Special days' })
const row = (page: Page, day: string) =>
  card(page).getByRole('listitem').filter({ has: page.getByRole('heading', { name: day }) })
const overflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)

test('special days: suggested, passed on, added, and chosen in Profile', async ({ browser }) => {
  test.setTimeout(120_000)
  const stamp = Date.now()
  const emailOf = (who: string) => `e2e-special-${who}-${stamp}@example.com`
  const ctx = await playwrightRequest.newContext()
  type Headers = Record<string, string>
  async function post(url: string, headers: Headers, data?: unknown) {
    const r = await ctx.post(`${API}${url}`, { headers, data })
    if (!r.ok()) throw new Error(`POST ${url}: ${r.status()} ${await r.text()}`)
    return (r.status() === 204 ? {} : await r.json()) as Record<string, string>
  }
  async function register(who: string): Promise<Headers> {
    const { access_token } = await post('/v1/auth/register', {}, {
      ai_agreement: true, email: emailOf(who), password, display_name: who,
    })
    return { Authorization: `Bearer ${access_token}` }
  }

  const owner = await register('owner')
  const editor = await register('editor')
  const viewer = await register('viewer')
  sql(`UPDATE users SET subscription_tier = 'family' WHERE email = '${emailOf('owner')}'`)
  await confirmEmail(emailOf('editor'))
  await confirmEmail(emailOf('viewer'))
  const { id: diaryId } = await post('/v1/diaries', owner, { name: 'Family Diary', timezone: 'UTC' })
  for (const [who, headers] of [['editor', editor], ['viewer', viewer]] as const) {
    const { token } = await post(`/v1/diaries/${diaryId}/invitations`, owner, { email: emailOf(who), role: who })
    await post(`/v1/invitations/${token}/accept`, headers)
  }

  // 1. The bell has a line per day; it opens the diary, where the card is.
  const page = await signedIn(browser, emailOf('owner'), CHRISTMAS)
  await page.goto('/diaries')
  const bell = page.getByRole('button', { name: /^Notices/ })
  await expect(bell).toHaveAccessibleName('Notices, 2 new', { timeout: 10_000 })
  await bell.click()
  const notices = page.getByRole('navigation').getByRole('region', { name: 'Notices' })
  await expect(notices.getByRole('link', { name: 'Add an entry for Christmas Eve?' })).toBeVisible()
  await notices.getByRole('link', { name: 'It’s Christmas Day. Add an entry?' }).click()
  await page.waitForURL(new RegExp(`/diaries/${diaryId}$`))
  await expect(card(page).getByRole('heading')).toHaveText(['Christmas Day', 'Christmas Eve'], { timeout: 10_000 })
  await expect(row(page, 'Christmas Eve')).toContainText('Add an entry for Friday, December 24?')

  // 2. Nothing sticks out, in light or dark, on either page.
  for (const theme of ['light', 'dark']) {
    const r = await ctx.patch(`${API}/v1/auth/me`, { headers: owner, data: { theme } })
    if (!r.ok()) throw new Error(`Theme: ${r.status()} ${await r.text()}`)
    await page.goto('/profile/special-days')
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await expect(page.getByRole('checkbox', { name: /Veterans Day/ })).toBeVisible({ timeout: 10_000 })
    await expect(page.getByRole('checkbox', { name: /Diwali/ })).toHaveCount(0) // closed at first (row 146)
    await page.getByRole('button', { name: 'Hindu, Sikh and Buddhist' }).click()
    await expect(page.getByRole('checkbox', { name: /Diwali/ })).toBeVisible()
    expect([theme, 'list', await overflow(page)]).toEqual([theme, 'list', 0])
    await page.goto(`/diaries/${diaryId}`)
    await expect(card(page)).toBeVisible({ timeout: 10_000 })
    expect([theme, 'card', await overflow(page)]).toEqual([theme, 'card', 0])
  }

  // 3. Not this year, taken back, and again: it stays away after a reload.
  const eve = row(page, 'Christmas Eve')
  await eve.getByRole('button', { name: 'Not this year' }).click()
  await expect(eve).toContainText('Not suggested again this year.')
  await eve.getByRole('button', { name: 'Undo' }).click()
  await expect(eve.getByRole('button', { name: 'Add entry' })).toBeVisible()
  await eve.getByRole('button', { name: 'Not this year' }).click()
  await expect(eve).toContainText('Not suggested again this year.')
  await page.reload()
  await expect(card(page).getByRole('heading')).toHaveText(['Christmas Day'], { timeout: 10_000 })

  // 4. The editor turns a day off for themselves. Theirs is another list than the owner's.
  const editing = await signedIn(browser, emailOf('editor'), CHRISTMAS)
  await editing.goto(`/diaries/${diaryId}`)
  await expect(card(editing).getByRole('heading')).toHaveText(['Christmas Day', 'Christmas Eve'], { timeout: 10_000 })
  await row(editing, 'Christmas Day').getByRole('button', { name: 'Don’t suggest again' }).click()
  await expect(row(editing, 'Christmas Day')).toContainText('Not suggested again.')
  await row(editing, 'Christmas Day').getByRole('link', { name: 'All special days' }).click()
  await expect(editing.getByRole('checkbox', { name: /Christmas Day/ })).not.toBeChecked({ timeout: 10_000 })
  await expect(editing.getByRole('checkbox', { name: /Christmas Eve/ })).toBeChecked()
  await editing.context().close()

  // 5. A viewer is offered nothing.
  const viewing = await signedIn(browser, emailOf('viewer'), CHRISTMAS)
  await viewing.goto(`/diaries/${diaryId}`)
  await expect(viewing.getByText('Shared by owner')).toBeVisible({ timeout: 10_000 })
  await viewing.waitForLoadState('networkidle')
  await expect(card(viewing)).toHaveCount(0)
  await viewing.context().close()

  // 6. The owner adds the entry: one draft, named and dated, open to write in.
  await row(page, 'Christmas Day').getByRole('button', { name: 'Add entry' }).dblclick()
  await page.waitForURL(/\/entries\//)
  await expect(page.getByRole('heading', { name: 'Christmas Day' })).toBeVisible({ timeout: 10_000 })
  const r = await ctx.get(`${API}/v1/diaries/${diaryId}/entries`, { headers: owner })
  const entries = await r.json() as { title: string; entry_date: string; status: string }[]
  expect(entries.map((e) => [e.title, e.entry_date, e.status])).toEqual([['Christmas Day', '2027-12-25', 'draft']])
  await page.goto(`/diaries/${diaryId}`)
  await page.waitForLoadState('networkidle')
  await expect(card(page)).toHaveCount(0)

  // 7. A day ticked in Profile is suggested when it comes.
  await page.goto('/profile')
  await page.getByRole('link', { name: 'Choose the days to suggest an entry for' }).click()
  await page.waitForURL(/\/profile\/special-days$/)
  const purim = page.getByRole('checkbox', { name: /Purim/ })
  await page.getByRole('button', { name: 'Jewish' }).click({ timeout: 10_000 })
  await expect(purim).not.toBeChecked({ timeout: 10_000 })
  await purim.click()
  await expect(purim).toBeChecked()
  await expect(purim).toBeEnabled()
  await page.reload()
  await page.getByRole('button', { name: 'Jewish · 1 on' }).click({ timeout: 10_000 })
  await expect(purim).toBeChecked()
  await page.context().close()
  const spring = await signedIn(browser, emailOf('owner'), PURIM)
  await spring.goto(`/diaries/${diaryId}`)
  await expect(card(spring).getByRole('heading')).toHaveText(['Purim'], { timeout: 10_000 })
  await spring.context().close()
  await ctx.dispose()
})

/**
 * E2E: the child's own special days (row 140, part 2). A header sets the date for these
 * browsers only, as in special-days.spec.ts. Twins with a diary each have a bell line each; the
 * owner passes on one birthday and adds an entry for the other, and turns on the half birthday
 * in the diary's settings; an editor turns the birthday off for themselves and finds it again
 * from Profile, and is never sent the birth date; a viewer sees none of it. A baby's month has
 * its own words. Nothing sticks out on a narrow phone, in light or dark.
 */

import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { test, expect, request as playwrightRequest, type Browser, type Page } from '@playwright/test'
import { confirmEmail } from './email'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const REPO_ROOT = path.resolve(__dirname, '../../..')
const password = 'Password1!'
const PHONE = { width: 360, height: 740 }
const BIRTHDAY = '2027-03-14T18:00:00Z'
const HALF_BIRTHDAY = '2027-09-15T18:00:00Z'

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
const boxes = (page: Page) => page.getByRole('group', { name: 'Suggest an entry on' })
const overflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)

test('the child’s own days: suggested, passed on, added, and chosen per diary', async ({ browser }) => {
  test.setTimeout(150_000)
  const stamp = Date.now()
  const emailOf = (who: string) => `e2e-childs-${who}-${stamp}@example.com`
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
  const child = { timezone: 'UTC', subject_relation: 'child', birth_date: '2023-03-14' }
  const { id: emma } = await post('/v1/diaries', owner, { ...child, name: 'Emma’s Diary', subject_name: 'Emma' })
  const { id: noah } = await post('/v1/diaries', owner, { ...child, name: 'Noah’s Diary', subject_name: 'Noah' })
  for (const [who, headers] of [['editor', editor], ['viewer', viewer]] as const) {
    const { token } = await post(`/v1/diaries/${emma}/invitations`, owner, { email: emailOf(who), role: who })
    await post(`/v1/invitations/${token}/accept`, headers)
  }

  // 1. A bell line for each twin, naming the diary; it opens that diary.
  const page = await signedIn(browser, emailOf('owner'), BIRTHDAY)
  await page.goto('/diaries')
  const bell = page.getByRole('button', { name: /^Notices/ })
  await expect(bell).toHaveAccessibleName('Notices, 2 new', { timeout: 10_000 })
  await bell.click()
  const notices = page.getByRole('navigation').getByRole('region', { name: 'Notices' })
  await expect(notices.getByRole('link', { name: 'Noah’s birthday today. Add an entry?' })).toContainText('Noah’s Diary')
  await notices.getByRole('link', { name: 'Emma’s birthday today. Add an entry?' }).click()
  await page.waitForURL(new RegExp(`/diaries/${emma}$`))
  await expect(card(page).getByRole('heading')).toHaveText(['Emma’s birthday'], { timeout: 10_000 })
  await expect(card(page)).toContainText('Add an entry for Sunday, March 14?')

  // 2. Nothing sticks out, in light or dark, on the card or in the settings.
  for (const theme of ['light', 'dark']) {
    const r = await ctx.patch(`${API}/v1/auth/me`, { headers: owner, data: { theme } })
    if (!r.ok()) throw new Error(`Theme: ${r.status()} ${await r.text()}`)
    await page.goto(`/diaries/${emma}/settings`)
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await expect(boxes(page).getByRole('checkbox', { name: 'Their birthday' })).toBeChecked({ timeout: 10_000 })
    expect([theme, 'settings', await overflow(page)]).toEqual([theme, 'settings', 0])
    await page.goto(`/diaries/${emma}`)
    await expect(card(page)).toBeVisible({ timeout: 10_000 })
    expect([theme, 'card', await overflow(page)]).toEqual([theme, 'card', 0])
  }

  // 3. Not this year for one twin leaves the other's.
  await page.goto(`/diaries/${noah}`)
  await card(page).getByRole('button', { name: 'Not this year' }).click({ timeout: 10_000 })
  await expect(card(page)).toContainText('Not suggested again this year.')
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Noah’s Diary' })).toBeVisible({ timeout: 10_000 })
  await page.waitForLoadState('networkidle')
  await expect(card(page)).toHaveCount(0)

  // 4. The half birthday is turned on in Emma's settings, and only there. No first year at four.
  await page.goto(`/diaries/${emma}/settings`)
  const half = boxes(page).getByRole('checkbox', { name: 'Their half birthday' })
  await expect(half).not.toBeChecked({ timeout: 10_000 })
  await expect(boxes(page).getByRole('checkbox')).toHaveCount(2)
  await half.click()
  await expect(half).toBeEnabled()
  await page.reload()
  await expect(half).toBeChecked({ timeout: 10_000 })

  // 5. An editor turns the birthday off for themselves, and finds it again from Profile.
  const editing = await signedIn(browser, emailOf('editor'), BIRTHDAY)
  await editing.goto(`/diaries/${emma}`)
  await card(editing).getByRole('button', { name: 'Don’t suggest again' }).click({ timeout: 10_000 })
  await expect(card(editing).getByRole('link', { name: 'Diary settings' })).toBeVisible()
  await editing.goto('/profile/special-days')
  await editing.getByRole('link', { name: 'Emma’s Diary' }).click({ timeout: 10_000 })
  await editing.waitForURL(new RegExp(`/diaries/${emma}/settings$`))
  await expect(boxes(editing).getByRole('checkbox', { name: 'Their birthday' })).not.toBeChecked({ timeout: 10_000 })
  await expect(boxes(editing).getByRole('checkbox', { name: 'Their half birthday' })).not.toBeChecked()
  await expect(editing.getByText('Only the diary owner can change the other settings.')).toBeVisible()
  expect(await overflow(editing)).toBe(0)
  await editing.context().close()
  for (const url of [`/v1/diaries/${emma}`, `/v1/diaries/${emma}/special-days/childs`]) {
    expect(await (await ctx.get(`${API}${url}`, { headers: editor })).text()).not.toContain('2023-03-14')
  }

  // 6. A viewer is offered nothing.
  const viewing = await signedIn(browser, emailOf('viewer'), BIRTHDAY)
  await viewing.goto(`/diaries/${emma}`)
  await expect(viewing.getByText('Shared by owner')).toBeVisible({ timeout: 10_000 })
  await viewing.waitForLoadState('networkidle')
  await expect(card(viewing)).toHaveCount(0)
  await viewing.context().close()

  // 7. The owner still has it, and adds the entry.
  await page.goto(`/diaries/${emma}`)
  await card(page).getByRole('button', { name: 'Add entry' }).click({ timeout: 10_000 })
  await page.waitForURL(/\/entries\//)
  await expect(page.getByRole('heading', { name: 'Emma’s birthday' })).toBeVisible({ timeout: 10_000 })
  await expect(page.getByText('4th birthday')).toBeVisible()
  const r = await ctx.get(`${API}/v1/diaries/${emma}/entries`, { headers: owner })
  const entries = await r.json() as { title: string; entry_date: string; status: string }[]
  expect(entries.map((e) => [e.title, e.entry_date, e.status])).toEqual([['Emma’s birthday', '2027-03-14', 'draft']])
  await page.context().close()

  // 8. Half a year on, the day after: Emma's half birthday, which Noah's diary doesn't have.
  const autumn = await signedIn(browser, emailOf('owner'), HALF_BIRTHDAY)
  await autumn.goto(`/diaries/${emma}`)
  await expect(card(autumn).getByRole('heading')).toHaveText(['Emma’s half birthday'], { timeout: 10_000 })
  await autumn.goto(`/diaries/${noah}`)
  await expect(autumn.getByRole('heading', { name: 'Noah’s Diary' })).toBeVisible({ timeout: 10_000 })
  await autumn.waitForLoadState('networkidle')
  await expect(card(autumn)).toHaveCount(0)
  await autumn.context().close()
  await ctx.dispose()
})

test('a baby’s months: turned on in the settings, and passed on by the month', async ({ browser }) => {
  const stamp = Date.now()
  const email = `e2e-baby-${stamp}@example.com`
  const ctx = await playwrightRequest.newContext()
  const signUp = await ctx.post(`${API}/v1/auth/register`, {
    data: { ai_agreement: true, email, password, display_name: 'owner' },
  })
  const headers = { Authorization: `Bearer ${(await signUp.json()).access_token}` }
  const made = await ctx.post(`${API}/v1/diaries`, {
    headers,
    data: { name: 'Baby diary', timezone: 'UTC', subject_relation: 'child', birth_date: '2026-10-31' },
  })
  expect(made.ok()).toBe(true)
  const { id: diaryId } = await made.json()

  // The last day of February, for a child born on the 31st.
  const page = await signedIn(browser, email, '2027-02-28T18:00:00Z')
  await page.goto(`/diaries/${diaryId}/settings`)
  const months = boxes(page).getByRole('checkbox', { name: /Each month of their first year/ })
  await expect(months).not.toBeChecked({ timeout: 10_000 })
  await months.click()
  await expect(months).toBeEnabled()
  expect(await overflow(page)).toBe(0)
  await page.goto(`/diaries/${diaryId}`)
  await expect(card(page).getByRole('heading')).toHaveText(['4 months old'], { timeout: 10_000 })
  await card(page).getByRole('button', { name: 'Not this month' }).click()
  await expect(card(page)).toContainText('Not suggested again this month.')
  await page.context().close()

  const later = await signedIn(browser, email, '2027-04-02T18:00:00Z')
  await later.goto(`/diaries/${diaryId}`)
  await expect(card(later).getByRole('heading')).toHaveText(['5 months old'], { timeout: 10_000 })
  await later.context().close()
  await ctx.dispose()
})

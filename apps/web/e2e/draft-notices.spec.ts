/**
 * E2E: new drafts in the bell (row 128). A draft the AI wrote and one an editor typed are one
 * line for the owner; the editor hears of the AI's only, the viewer of neither. Opening the
 * bell clears its number and keeps the line; the line opens the diary on its drafts and is
 * gone after that. On the open diary it brings in a newer draft. The switch in Profile stops
 * it. Nothing sticks out on a narrow phone, in light or dark.
 */

import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'
import { confirmEmail } from './email'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const REPO_ROOT = path.resolve(__dirname, '../../..')
const password = 'Password1!'
const PHONE = { width: 360, height: 740 }
const DIARY = 'The Family Diary of a Very Long Name'

function sql(statement: string) {
  execFileSync(
    'docker',
    ['compose', '-f', 'docker-compose.yml', '-f', 'docker-compose.test.yml', 'exec', '-T',
      'postgres', 'psql', '-U', 'perfectday', '-d', 'perfectday_test', '-v', 'ON_ERROR_STOP=1', '-c', statement],
    { cwd: REPO_ROOT, stdio: 'pipe' },
  )
}

const bell = (page: Page) => page.getByRole('button', { name: /^Notices/ })
const bellList = (page: Page) => page.getByRole('navigation').getByRole('region', { name: 'Notices' })

test('new drafts ring the bell for those who may edit, and open on the Draft list', async ({ browser }) => {
  test.setTimeout(90_000)
  const stamp = Date.now()
  const emailOf = (who: string) => `e2e-draft-bell-${who}-${stamp}@example.com`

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
  async function linesFor(headers: Headers) {
    const r = await ctx.get(`${API}/v1/bell`, { headers })
    if (!r.ok()) throw new Error(`Bell: ${r.status()} ${await r.text()}`)
    const { notices } = await r.json() as { notices: { kind: string; drafts: number }[] }
    return notices.map((n) => [n.kind, n.drafts])
  }

  const owner = await register('owner')
  const editor = await register('editor')
  const viewer = await register('viewer')
  sql(`UPDATE users SET subscription_tier = 'family' WHERE email = '${emailOf('owner')}'`)
  await confirmEmail(emailOf('editor'))
  await confirmEmail(emailOf('viewer'))
  const { id: diaryId } = await post('/v1/diaries', owner, { name: DIARY, timezone: 'UTC' })
  for (const [who, headers] of [['editor', editor], ['viewer', viewer]] as const) {
    const { token } = await post(`/v1/diaries/${diaryId}/invitations`, owner, { email: emailOf(who), role: who })
    await post(`/v1/invitations/${token}/accept`, headers)
  }
  const typed = (title: string) =>
    post(`/v1/diaries/${diaryId}/entries`, editor, { entry_date: '2026-05-16', title, body_markdown: 'We went out.' })
  await typed('Swings at the park')
  // The test stack has no AI, so make this one look like the AI wrote it.
  const { id: aiDraft } = await typed('Library morning')
  sql(`UPDATE entries SET created_by_user_id = NULL WHERE id = '${aiDraft}'`)
  sql(`INSERT INTO llm_generations (id, entry_id, model, prompt_hash, status, mode)
       VALUES (gen_random_uuid(), '${aiDraft}', 'test', 'test', 'success', 'events')`)

  expect(await linesFor(owner)).toEqual([['drafts', 2]])
  expect(await linesFor(editor)).toEqual([['drafts', 1]])
  expect(await linesFor(viewer)).toEqual([])

  // 1. The owner's bell counts one line, not two drafts. Opening it clears the number only.
  const page = await (await browser.newContext({ viewport: PHONE })).newPage()
  await page.goto('/login')
  await page.fill('#email', emailOf('owner'))
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/diaries$/, { timeout: 15_000 })
  await expect(bell(page)).toHaveAccessibleName('Notices, 1 new', { timeout: 10_000 })
  await bell(page).click()
  const line = bellList(page).getByRole('link', { name: `2 new drafts to look at in ${DIARY}` })
  await expect(line).toBeVisible()
  await expect(bell(page)).toHaveAccessibleName('Notices')

  // 2. Nothing sticks out, in light or dark.
  for (const theme of ['light', 'dark']) {
    const r = await ctx.patch(`${API}/v1/auth/me`, { headers: owner, data: { theme } })
    if (!r.ok()) throw new Error(`Theme: ${r.status()} ${await r.text()}`)
    await page.goto('/diaries')
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await bell(page).click()
    await expect(line).toBeVisible()
    const box = (await bellList(page).boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(PHONE.width)
    const extra = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
    expect([theme, extra]).toEqual([theme, 0])
  }

  // 3. The line opens the page to review them, and is gone after that.
  await line.click()
  await page.waitForURL(new RegExp(`/diaries/${diaryId}/review$`))
  await expect(page.getByRole('heading', { name: 'Library morning' })).toBeVisible({ timeout: 10_000 })
  await expect(page.getByRole('heading', { name: 'Swings at the park' })).toBeVisible()
  await bell(page).click()
  await expect(bellList(page).getByText(/^Nothing new yet/)).toBeVisible()
  await bell(page).click()
  expect(await linesFor(editor)).toEqual([['drafts', 1]]) // the editor hasn't looked

  // 4. Another draft while that page is open: the line brings it in, on the same page.
  await typed('Ducks at the pond')
  await bell(page).click()
  await bellList(page).getByRole('link', { name: `1 new draft to look at in ${DIARY}` }).click()
  await expect(page.getByRole('heading', { name: 'Ducks at the pond' })).toBeVisible({ timeout: 10_000 })

  // 5. Switched off, a new draft makes no line.
  await page.goto('/profile')
  const diaryNotices = page.getByRole('switch', { name: 'Diary notifications' })
  await expect(diaryNotices).toBeChecked()
  await diaryNotices.click()
  await expect(diaryNotices).not.toBeChecked()
  await expect(diaryNotices).toBeEnabled()
  await typed('Rainy day')
  expect(await linesFor(owner)).toEqual([])

  await page.context().close()
  await ctx.dispose()
})

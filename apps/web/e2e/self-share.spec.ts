/**
 * E2E: entries that share themselves (row 169), on a phone. The owner sets a rule to share
 * automatically, adds a photo to its draft, and reads the story there and then. The banner, the
 * badge and the bell all say that it will be shared. "Keep as draft" stops one for good; the
 * other goes out after its 24 hours, once. The viewer sees nothing of it before.
 */

import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'
import { confirmEmail } from './email'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const REPO_ROOT = path.resolve(__dirname, '../../..')
const password = 'Password1!'
const PHONE = { width: 360, height: 740 }

const inStack = (...command: string[]) =>
  execFileSync('docker', ['compose', '-f', 'docker-compose.yml', '-f', 'docker-compose.test.yml', 'exec', '-T', ...command], {
    cwd: REPO_ROOT,
    stdio: 'pipe',
  })
const sql = (statement: string) =>
  inStack('postgres', 'psql', '-U', 'perfectday', '-d', 'perfectday_test', '-v', 'ON_ERROR_STOP=1', '-c', statement)
/** What beat does every five minutes. */
const fiveMinutes = () =>
  inStack('api', 'python', '-c', 'from app.workers.beat_tasks import share_entries; share_entries()')

const overflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
const banner = (page: Page) => page.getByRole('region', { name: 'About to be shared' })

test('a rule shares its entries: read it, stop one, and the other goes out once', async ({ browser }, info) => {
  test.setTimeout(150_000)
  const stamp = Date.now()
  const emailOf = (who: string) => `e2e-self-share-${who}-${stamp}@example.com`
  const ctx = await playwrightRequest.newContext()
  type Headers = Record<string, string>
  async function call<T = Record<string, string>>(method: 'post' | 'get', url: string, headers: Headers, data?: unknown) {
    const r = await ctx[method](`${API}${url}`, { headers, data })
    if (!r.ok()) throw new Error(`${method} ${url}: ${r.status()} ${await r.text()}`)
    return (r.status() === 204 ? {} : await r.json()) as T
  }
  async function register(who: string): Promise<Headers> {
    const { access_token } = await call('post', '/v1/auth/register', {}, { ai_agreement: true, email: emailOf(who), password, display_name: who })
    return { Authorization: `Bearer ${access_token}` }
  }
  async function open(who: string) {
    const page = await (await browser.newContext({ viewport: PHONE })).newPage()
    await page.goto('/login')
    await page.fill('#email', emailOf(who))
    await page.fill('#password', password)
    await page.click('button[type=submit]')
    await page.waitForURL(/\/diaries$/, { timeout: 15_000 })
    return page
  }
  async function looksRight(page: Page, name: string) {
    for (const colorScheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme })
      expect(await overflow(page)).toBeLessThanOrEqual(0)
      await info.attach(`${name}-${colorScheme}`, { body: await page.screenshot(), contentType: 'image/png' })
    }
  }

  const owner = await register('owner')
  const viewer = await register('viewer')
  await confirmEmail(emailOf('viewer'))
  const { id: diaryId } = await call('post', '/v1/diaries', owner, { name: 'The Family Diary of a Very Long Name', timezone: 'UTC' })
  const { token } = await call('post', `/v1/diaries/${diaryId}/invitations`, owner, { email: emailOf('viewer'), role: 'viewer' })
  await call('post', `/v1/invitations/${token}/accept`, viewer)

  // 1. The setting, on the rule's own page.
  const { id: ruleId } = await call('post', `/v1/diaries/${diaryId}/rules`, owner, {
    name: 'Zoo', condition: { op: 'AND', children: [{ field: 'title', op: 'contains', value: 'zoo' }] },
  })
  const page = await open('owner')
  await page.goto(`/rules/${ruleId}`)
  await expect(page.getByRole('radio', { name: /^Ask me to share/ })).toBeChecked()
  await page.getByRole('radio', { name: /^Share automatically/ }).check()
  await looksRight(page, 'rule')
  await page.getByRole('button', { name: 'Save Rule' }).click()
  await page.waitForURL(/\/rules$/)
  await expect(page.getByText('Shares automatically')).toBeVisible()

  // The test stack has no AI and no calendar: two drafts as if the rule and the AI made them.
  async function draft(title: string) {
    const { id } = await call('post', `/v1/diaries/${diaryId}/entries`, owner, {
      entry_date: '2026-05-16', title, body_markdown: 'We saw the lions.',
    })
    sql(`UPDATE entries SET created_by = 'auto', creation_source = 'rule', created_by_user_id = NULL, body_source = 'llm' WHERE id = '${id}'`)
    sql(`INSERT INTO entry_rule_matches (entry_id, rule_id) VALUES ('${id}', '${ruleId}')`)
    sql(`INSERT INTO events (id, diary_id, entry_id, source, external_id, occurred_at, payload) VALUES
         (gen_random_uuid(), '${diaryId}', '${id}', 'google_calendar', 'zoo-${id}', '2026-05-16T10:00:00Z', '{"summary": "Zoo", "visibility": "default"}')`)
    return id
  }
  async function photo() {
    const r = await ctx.post(`${API}/v1/photos`, {
      headers: { ...owner, 'Content-Type': 'image/jpeg' },
      data: fs.readFileSync(path.join(__dirname, 'fixtures/sample.jpg')),
    })
    return ((await r.json()) as { id: string }).id
  }
  const lions = await draft('Lions at the zoo')
  const bears = await draft('Bears at the zoo')
  fiveMinutes()
  await page.goto(`/diaries/${diaryId}`)
  await page.getByRole('button', { name: 'Draft', exact: true }).click()
  await expect(page.getByText('Add a photo and this shares itself 24 hours later.')).toHaveCount(2)
  await expect(banner(page)).toHaveCount(0)

  // 2. A photo from the Photos page: the story is there to read, with when it goes out.
  await photo()
  await page.goto('/photos')
  await page.getByRole('button', { name: 'Select', exact: true }).click()
  await page.getByRole('button', { name: /^Select all/ }).click()
  await page.getByRole('button', { name: 'Add to entry' }).click()
  await page.getByRole('searchbox', { name: 'Find an entry' }).fill('Lions')
  await page.getByRole('button', { name: /^Lions at the zoo/ }).click()
  const story = page.getByRole('region', { name: 'Lions at the zoo' })
  await expect(story).toContainText('We saw the lions.')
  await expect(story).toContainText('Shares itself with 1 person in about 24 hours')
  await expect(story.getByRole('button', { name: 'Keep as draft' })).toBeInViewport()
  await looksRight(page, 'added')

  // 3. Everywhere it can be seen: the list of diaries, the diary on Published, the Feed, the bell.
  await call('post', `/v1/entries/${bears}/photos`, owner, { photo_id: (await call<{ photos: { id: string }[] }>('get', `/v1/entries/${lions}`, owner)).photos[0].id })
  fiveMinutes()
  for (const url of ['/diaries', `/diaries/${diaryId}`, '/feed']) {
    await page.goto(url)
    await expect(banner(page).getByRole('listitem')).toHaveCount(2)
    await expect(banner(page)).toContainText(/'Lions at the zoo'.* will be shared with 1 person tomorrow at /)
    await expect(banner(page)).toBeInViewport()
    await looksRight(page, `banner${url.replace(/\W/g, '-').slice(0, 12)}`)
  }
  await page.getByRole('button', { name: /^Notices/ }).click()
  await expect(page.getByRole('link', { name: /'Lions at the zoo' will be shared with 1 person tomorrow at / })).toBeVisible()

  // 4. Keep the bears, from the banner on the diary: their card is a plain draft again.
  await page.goto(`/diaries/${diaryId}`)
  await page.getByRole('button', { name: 'Draft', exact: true }).click()
  await expect(page.locator('.status-sharing')).toHaveCount(2)
  await looksRight(page, 'drafts')
  await banner(page).getByRole('listitem').filter({ hasText: 'Bears' }).getByRole('button', { name: 'Keep as draft' }).click()
  await expect(banner(page).getByRole('listitem')).toHaveCount(1)
  await expect(page.locator('.status-sharing')).toHaveCount(1)
  await expect(page.getByText('This stays a draft until you publish it.')).toBeVisible()

  // 5. The viewer knows nothing of it, until the day is over.
  expect(await call('get', '/v1/self-shares', viewer)).toEqual({ entries: [] })
  const theirs = async () => (await call<{ id: string }[]>('get', `/v1/diaries/${diaryId}/entries`, viewer)).map((e) => e.id)
  expect(await theirs()).toEqual([])
  sql(`UPDATE entry_self_shares SET shares_at = now() - interval '1 minute' WHERE entry_id IN ('${lions}', '${bears}') AND shares_at IS NOT NULL`)
  fiveMinutes()
  fiveMinutes()
  expect(await theirs()).toEqual([lions])
  await page.goto('/diaries')
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
  await expect(banner(page)).toHaveCount(0)
  await page.getByRole('button', { name: /^Notices/ }).click()
  await expect(page.getByRole('link', { name: "'Lions at the zoo' was shared with 1 person" })).toHaveCount(1)
})

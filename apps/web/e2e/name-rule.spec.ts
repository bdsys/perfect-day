import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'
import { AGREED_AT } from './agreed'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'
const REPO_ROOT = path.resolve(__dirname, '../../..')

// A user on the Family plan, so one user can own the diaries these tests make (Free allows one).
// Family allows four diaries, and these tests use all four: a new test needs another user.
// One user for the whole run avoids the auth rate limit.
function setFamily(email: string) {
  execFileSync(
    'docker',
    ['compose', '-f', 'docker-compose.yml', '-f', 'docker-compose.test.yml', 'exec', '-T',
      'postgres', 'psql', '-U', 'perfectday', '-d', 'perfectday_test', '-v', 'ON_ERROR_STOP=1',
      '-c', `UPDATE users SET subscription_tier = 'family' WHERE email = '${email}'`],
    { cwd: REPO_ROOT, stdio: 'pipe' },
  )
}

interface User { email: string; token: string; headers: Record<string, string> }
interface RuleOut {
  id: string
  name: string
  source: string
  enabled: boolean
  conditions_edited: boolean
  condition: Record<string, unknown>
}

let user: User

test.beforeAll(async () => {
  const ctx = await playwrightRequest.newContext()
  const email = `e2e-name-rule-${Date.now()}-${Math.random().toString(36).slice(2)}@example.com`
  const resp = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email, password } })
  if (!resp.ok()) throw new Error(`Register failed: ${resp.status()} ${await resp.text()}`)
  const { access_token: token } = await resp.json() as { access_token: string }
  setFamily(email)
  user = { email, token, headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` } }
  await ctx.dispose()
})

async function createDiary(data: Record<string, unknown>): Promise<string> {
  const ctx = await playwrightRequest.newContext()
  const resp = await ctx.post(`${API}/v1/diaries`, { headers: user.headers, data: { timezone: 'UTC', ...data } })
  if (!resp.ok()) throw new Error(`Create diary failed: ${resp.status()} ${await resp.text()}`)
  const { id } = await resp.json() as { id: string }
  await ctx.dispose()
  return id
}

async function listRules(diaryId: string): Promise<RuleOut[]> {
  const ctx = await playwrightRequest.newContext()
  const resp = await ctx.get(`${API}/v1/diaries/${diaryId}/rules`, { headers: user.headers })
  if (!resp.ok()) throw new Error(`List rules failed: ${resp.status()} ${await resp.text()}`)
  const rules = await resp.json() as RuleOut[]
  await ctx.dispose()
  return rules
}

async function patchRule(ruleId: string, data: Record<string, unknown>) {
  const ctx = await playwrightRequest.newContext()
  const resp = await ctx.patch(`${API}/v1/rules/${ruleId}`, { headers: user.headers, data })
  if (!resp.ok()) throw new Error(`Patch rule failed: ${resp.status()} ${await resp.text()}`)
  await ctx.dispose()
}

async function mockAuth(page: Page) {
  await page.route(`${API}/v1/auth/refresh`, (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ access_token: user.token }),
    }),
  )
  await page.route(`${API}/v1/auth/me`, (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ ai_agreed_at: AGREED_AT, id: 'test-user', email: user.email, display_name: null }),
    }),
  )
}

const isRulesList = (url: string) => /\/v1\/diaries\/[^/]+\/rules$/.test(new URL(url).pathname)

test.describe('The name rule', () => {
  test('a diary about Emma gets a rule, deleting it sticks, and a rename does not bring it back', async ({ page }) => {
    await mockAuth(page)
    await page.goto('/diaries/new')

    // The form says what will be looked for, as the name is typed.
    await page.getByLabel('Name', { exact: true }).fill("Emma's diary")
    await page.getByRole('button', { name: 'My child' }).click()
    await page.getByLabel(/their name/i).fill('Emma Rose')
    await expect(
      page.getByText('When a calendar event mentions "Emma", we\'ll start a draft for you. You can change this on the rules page.'),
    ).toBeVisible()
    await expect(page.getByRole('switch', { name: 'Start drafts from my calendar' })).toBeChecked()
    await page.getByRole('button', { name: 'Create diary' }).click()
    await page.waitForURL(/\/diaries\/(?!new$)[^/]+$/, { timeout: 15_000 })
    const diaryId = page.url().split('/').pop() as string

    // The rules page shows the rule, marked as auto-created.
    await page.goto(`/diaries/${diaryId}/rules`)
    await expect(page.getByText('Events that mention Emma', { exact: true })).toBeVisible()
    await expect(page.getByText('Auto-created', { exact: true })).toBeVisible()
    expect((await listRules(diaryId)).map((r) => r.source)).toEqual(['auto_name'])

    // Settings says it too, while the rule is on and unedited.
    await page.goto(`/diaries/${diaryId}/settings`)
    await expect(
      page.getByText('When a calendar event mentions "Emma", we\'ll start a draft for you. You can change this on the rules page.'),
    ).toBeVisible()

    // Delete it.
    await page.goto(`/diaries/${diaryId}/rules`)
    page.once('dialog', (d) => d.accept())
    await page.getByRole('button', { name: 'Delete', exact: true }).click()
    await expect(page.getByText('Events that mention Emma', { exact: true })).toHaveCount(0)
    await expect(page.getByText(/No rules yet/)).toBeVisible()
    expect(await listRules(diaryId)).toEqual([])

    // Rename the person in settings. No rule comes back.
    await page.goto(`/diaries/${diaryId}/settings`)
    await page.getByLabel(/their name/i).fill('Olivia')
    await page.getByRole('button', { name: 'Save changes' }).click()
    await page.waitForURL(`**/diaries/${diaryId}`, { timeout: 10_000 })
    expect(await listRules(diaryId)).toEqual([])
    await page.goto(`/diaries/${diaryId}/rules`)
    await expect(page.getByText(/No rules yet/)).toBeVisible()
    await expect(page.getByText('Events that mention Olivia', { exact: true })).toHaveCount(0)
  })

  test('the settings text goes away once the rule\'s conditions are edited', async ({ page }) => {
    await mockAuth(page)
    const diaryId = await createDiary({ name: 'Edit conditions', subject_relation: 'child', subject_name: 'Maya' })
    const [rule] = await listRules(diaryId)
    expect(rule.source).toBe('auto_name')
    const text = 'When a calendar event mentions "Maya", we\'ll start a draft for you. You can change this on the rules page.'

    await page.goto(`/diaries/${diaryId}/settings`)
    await expect(page.getByText(text)).toBeVisible()

    // Edit the conditions: the rule now looks for a different word.
    await patchRule(rule.id, {
      condition: { op: 'OR', children: [{ field: 'title', op: 'contains_word', value: 'Mayas' }] },
    })

    const listed = page.waitForResponse((r) => isRulesList(r.url()) && r.request().method() === 'GET')
    await page.reload()
    await (await listed).finished() // the whole answer, not just its headers
    await expect(page.getByLabel(/their name/i)).toHaveValue('Maya')
    // Two frames, so the page has drawn the answer: before it, the text is absent anyway.
    await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))))
    await expect(page.getByText(text)).toHaveCount(0)

    // The label stays on the rules page.
    await page.goto(`/diaries/${diaryId}/rules`)
    await expect(page.getByText('Auto-created', { exact: true })).toBeVisible()
  })

  test.describe('on a 360px wide phone', () => {
    test.use({ viewport: { width: 360, height: 800 } })

    async function expectRuleRowFits(page: Page, diaryId: string, title: string) {
      await mockAuth(page)
      await page.goto(`/diaries/${diaryId}/rules`)
      await expect(page.getByText(title, { exact: true })).toBeVisible()

      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      )
      expect(overflow).toBeLessThanOrEqual(0)

      for (const name of ['Disable', 'Edit', 'Delete']) {
        const button = page.getByRole('button', { name, exact: true })
        await expect(button).toBeVisible()
        const box = await button.boundingBox()
        expect(box).not.toBeNull()
        expect(box!.x).toBeGreaterThanOrEqual(0)
        expect(box!.x + box!.width).toBeLessThanOrEqual(360)
      }
    }

    test('a family diary with a long name', async ({ page }) => {
      const name = 'The Extraordinarily Hyphenated Wellington Fitzgerald Lass Family'
      const diaryId = await createDiary({ name: 'Family long', subject_relation: 'family', subject_name: name })
      await expectRuleRowFits(page, diaryId, `Events that mention ${name}`)
    })

    test('a name that is one long word', async ({ page }) => {
      const word = 'Abcdefghij'.repeat(6)
      expect(word).toHaveLength(60)
      const diaryId = await createDiary({ name: 'Long word', subject_relation: 'child', subject_name: word })
      await expectRuleRowFits(page, diaryId, `Events that mention ${word}`)
    })
  })
})

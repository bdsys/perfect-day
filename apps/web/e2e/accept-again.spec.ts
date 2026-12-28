/**
 * E2E: accepting again when the terms change (tracker row 133).
 *
 * An account from before the terms is made by registering and then setting back what it
 * agreed to in the database, as ai-agreement.spec.ts does. The API refuses it from that
 * moment, so doing it with a page open is what a release looks like to an open tab.
 */

import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const REPO_ROOT = path.resolve(__dirname, '../../..')
const password = 'Password1!'
const WHATS_NEW = 'Perfect Day now has terms of service and a privacy policy.'

function setBack(email: string, version = '2026-12-16') {
  execFileSync(
    'docker',
    ['compose', '-f', 'docker-compose.yml', '-f', 'docker-compose.test.yml', 'exec', '-T',
      'postgres', 'psql', '-U', 'perfectday', '-d', 'perfectday_test', '-v', 'ON_ERROR_STOP=1',
      '-c', `UPDATE users SET agreed_change = NULL, ai_agreement_version = '${version}' WHERE email = '${email}'`],
    { cwd: REPO_ROOT, stdio: 'pipe' },
  )
}

async function register(name: string) {
  const email = `e2e-${name}-${Date.now()}@example.com`
  const ctx = await playwrightRequest.newContext()
  const reg = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email, password } })
  expect(reg.ok()).toBe(true)
  const headers = { Authorization: `Bearer ${(await reg.json()).access_token}` }
  const post = async (url: string, data: object) => {
    const r = await ctx.post(`${API}${url}`, { headers, data })
    expect(r.ok()).toBe(true)
    return r.json()
  }
  return { email, headers, ctx, post }
}

async function login(page: Page, email: string) {
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
}

const agreement = (page: Page) => page.getByRole('heading', { name: 'Before you go on' })

test('an early account is asked once, on every device, and the API refuses it meanwhile', async ({ page, browser }) => {
  const { email, headers, ctx } = await register('early')
  setBack(email)

  await login(page, email)
  await expect(agreement(page)).toBeVisible({ timeout: 10_000 })
  await expect(page.getByText(WHATS_NEW)).toBeVisible()
  await expect(page.getByRole('button', { name: 'I agree' })).toBeDisabled()
  const refused = await ctx.get(`${API}/v1/diaries`, { headers })
  expect(refused.status()).toBe(403)
  expect((await refused.json()).error.code).toBe('agreement_required')

  // The pages it links to open without agreeing.
  for (const [link, title] of [['Terms of service', 'Terms of service'], ['Privacy policy', 'Privacy policy']]) {
    await page.locator('label.ai-agreement').getByRole('link', { name: link }).click()
    await expect(page.getByRole('heading', { level: 1, name: title })).toBeVisible()
    await page.goto('/diaries')
    await expect(agreement(page)).toBeVisible()
  }

  await page.getByRole('checkbox').check()
  await page.getByRole('button', { name: 'I agree' }).click()
  await expect(agreement(page)).toHaveCount(0, { timeout: 10_000 })
  await expect(page).toHaveURL(/\/diaries/)
  await page.reload()
  await expect(page.getByRole('link', { name: 'Diaries' }).first()).toBeVisible()
  await expect(agreement(page)).toHaveCount(0)

  const other = await browser.newContext()
  const phone = await other.newPage()
  await login(phone, email)
  await phone.waitForURL(/\/diaries/)
  await expect(agreement(phone)).toHaveCount(0)
  await other.close()
  await ctx.dispose()
})

test('someone writing an entry agrees, and what they wrote is saved', async ({ page }) => {
  const { email, ctx, post } = await register('writing')
  const diary = await post('/v1/diaries', { name: 'Open Tab Diary', timezone: 'UTC' })
  const entry = await post(`/v1/diaries/${diary.id}/entries`, {
    entry_date: new Date().toISOString().slice(0, 10), title: 'Ducks', body_markdown: 'As saved.',
  })
  await login(page, email)
  await page.waitForURL(/\/diaries/)
  await page.goto(`/entries/${entry.id}`)
  await page.getByRole('button', { name: 'Edit', exact: true }).click()
  await page.fill('#entry-body', 'We fed the ducks.')

  setBack(email)
  await page.getByRole('button', { name: 'Save', exact: true }).click()

  await expect(agreement(page)).toBeVisible({ timeout: 10_000 })
  await expect(page.getByText(/Anything you were writing is still here/)).toBeVisible()
  await expect(page.locator('#entry-body')).toBeHidden()
  await page.getByRole('checkbox').check()
  await page.getByRole('button', { name: 'I agree' }).click()

  await expect(agreement(page)).toHaveCount(0, { timeout: 10_000 })
  await expect(page.getByText('We fed the ducks.')).toBeVisible({ timeout: 10_000 })
  await page.reload()
  await expect(page.getByText('We fed the ducks.')).toBeVisible({ timeout: 10_000 })
  await ctx.dispose()
})

test('asked before saving: the text is still in the form', async ({ page }) => {
  const { email, ctx, post } = await register('unsaved')
  const diary = await post('/v1/diaries', { name: 'Unsaved Diary', timezone: 'UTC' })
  const entry = await post(`/v1/diaries/${diary.id}/entries`, {
    entry_date: new Date().toISOString().slice(0, 10), title: 'Ducks', body_markdown: 'As saved.',
  })
  await login(page, email)
  await page.waitForURL(/\/diaries/)
  await page.goto(`/entries/${entry.id}`)
  await page.getByRole('button', { name: 'Edit', exact: true }).click()
  await page.fill('#entry-body', 'Half a sentence about')

  setBack(email)
  await page.getByRole('button', { name: /^Notices/ }).click() // any request will do
  await expect(agreement(page)).toBeVisible({ timeout: 10_000 })
  await page.getByRole('checkbox').check()
  await page.getByRole('button', { name: 'I agree' }).click()
  await expect(agreement(page)).toHaveCount(0, { timeout: 10_000 })
  await page.waitForLoadState('networkidle')
  await expect(page.locator('#entry-body')).toHaveValue('Half a sentence about')
  await ctx.dispose()
})

test('someone who would rather not can delete the account, or sign out', async ({ page }) => {
  const { email, ctx } = await register('rather-not')
  setBack(email)
  await login(page, email)
  await expect(agreement(page)).toBeVisible({ timeout: 10_000 })
  await page.getByRole('link', { name: 'delete your account' }).click()
  await page.waitForURL(/\/profile/)
  await expect(page.getByRole('button', { name: 'Delete account…' })).toBeVisible()

  await page.goto('/diaries')
  await agreement(page).waitFor()
  await page.getByRole('button', { name: 'Sign out' }).click()
  await page.waitForURL(/\/login/)
  await ctx.dispose()
})

test('an account that accepted all three on 23 December is not asked', async ({ page }) => {
  const { email, ctx } = await register('all-three')
  setBack(email, '2026-12-23')
  await login(page, email)
  await page.waitForURL(/\/diaries/)
  await expect(page.getByRole('link', { name: 'Diaries' }).first()).toBeVisible()
  await expect(agreement(page)).toHaveCount(0)
  await ctx.dispose()
})

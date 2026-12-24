/**
 * E2E: the AI agreement (tracker row 112) and the "What we do with AI" page (row 95).
 *
 * An account from before the agreement (its agreement cleared in the database, as
 * tier-limits.spec.ts seeds) sees the agreement once, in place of the app; /ai opens
 * without it; agreeing lets the app through. Email sign-up needs its box ticked.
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

test('an account that has not agreed sees the agreement once, and /ai still opens', async ({ page }) => {
  const email = `e2e-agree-${Date.now()}@example.com`
  const ctx = await playwrightRequest.newContext()
  const reg = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email, password } })
  expect(reg.ok()).toBe(true)
  await ctx.dispose()
  sql(`UPDATE users SET ai_agreed_at = NULL, ai_agreement_version = NULL WHERE email = '${email}'`)

  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')

  await expect(page.getByRole('heading', { name: 'Before you start' })).toBeVisible({ timeout: 10_000 })
  await expect(page.getByRole('button', { name: 'I agree' })).toBeDisabled()

  // The agreement's own link opens the page, not the agreement again.
  await page.getByRole('link', { name: 'What we do with AI' }).first().click()
  await expect(page).toHaveURL(/\/ai$/)
  await expect(page.getByRole('heading', { level: 1, name: 'What we do with AI' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Before you start' })).toHaveCount(0)

  await page.goto('/diaries')
  await expect(page.getByRole('heading', { name: 'Before you start' })).toBeVisible()
  await page.getByRole('checkbox').check()
  await page.getByRole('button', { name: 'I agree' }).click()
  await expect(page.getByRole('heading', { name: 'Before you start' })).toHaveCount(0, { timeout: 10_000 })
  await expect(page).toHaveURL(/\/diaries/)

  // Once: a reload goes straight to the app.
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Before you start' })).toHaveCount(0)
})

test('email sign-up needs the agreement box ticked', async ({ page }) => {
  const email = `e2e-signup-agree-${Date.now()}@example.com`
  await page.goto('/register')
  await page.fill('#email', email)
  await page.fill('#password', password)
  const create = page.getByRole('button', { name: 'Create account' })
  await expect(create).toBeDisabled()
  await page.getByRole('checkbox').check()
  await create.click()
  await page.waitForURL(/\/diaries/, { timeout: 10_000 })
  await expect(page.getByRole('heading', { name: 'Before you start' })).toHaveCount(0)
})

test('/ai is public', async ({ page }) => {
  await page.goto('/ai')
  await expect(page.getByRole('heading', { level: 1, name: 'What we do with AI' })).toBeVisible()
  await expect(page.getByText(/^Last changed /)).toBeVisible()
})

test('the sign-up box links to the terms and the privacy policy, and both are public', async ({ page }) => {
  await page.goto('/register')
  const label = page.locator('label.ai-agreement')
  await expect(label.getByRole('link', { name: 'Terms of service' })).toHaveAttribute('href', '/terms')
  await expect(label.getByRole('link', { name: 'Privacy policy' })).toHaveAttribute('href', '/privacy')
  for (const [path, title] of [['/privacy', 'Privacy policy'], ['/terms', 'Terms of service']]) {
    await page.goto(path)
    await expect(page.getByRole('heading', { level: 1, name: title })).toBeVisible()
    const footer = page.getByRole('contentinfo')
    await expect(footer.getByRole('link', { name: 'Privacy policy' })).toBeVisible()
    await expect(footer.getByRole('link', { name: 'Terms of service' })).toBeVisible()
  }
})

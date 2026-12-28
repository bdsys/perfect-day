/**
 * E2E: the photo storage limit. Filling a plan for real would take a gigabyte, so one photo's
 * size is changed in the database to the limit that the API itself reports.
 */
import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { test, expect, request as playwrightRequest } from '@playwright/test'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const REPO_ROOT = path.resolve(__dirname, '../../..')
const FIXTURE = path.join(__dirname, 'fixtures/sample.jpg')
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

test('a full plan keeps every photo, says so, and takes no more until one is deleted', async ({ page }) => {
  const ctx = await playwrightRequest.newContext()
  const email = `e2e-storage-${Date.now()}@example.com`
  const reg = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email, password } })
  expect(reg.ok()).toBe(true)
  const { access_token } = (await reg.json()) as { access_token: string }
  const plan = await ctx.get(`${API}/v1/auth/me/plan`, { headers: { Authorization: `Bearer ${access_token}` } })
  const { storage } = (await plan.json()) as { storage: { limit_bytes: number } }
  await ctx.dispose()

  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/diaries/, { timeout: 10_000 })

  await page.goto('/photos')
  const choose = page.locator('input[type=file]')
  await choose.setInputFiles(FIXTURE)
  await expect(page.locator('li[data-photo-id]')).toHaveCount(1)
  await expect(page.getByText(/^You use less than 0\.1 GB of /)).toBeVisible()

  sql(`UPDATE photos SET bytes = ${storage.limit_bytes} FROM users WHERE users.id = photos.user_id AND users.email = '${email}'`)
  await page.reload()
  await expect(page.getByText(/Photo storage is full\. Everything already here stays/)).toBeVisible()
  // The photo that is there needs no room. Another one does.
  await choose.setInputFiles(FIXTURE)
  await expect(page.getByText('Already in your library', { exact: true })).toBeVisible()
  await choose.setInputFiles({
    name: 'another.jpg',
    mimeType: 'image/jpeg',
    buffer: Buffer.concat([fs.readFileSync(FIXTURE), Buffer.from('another')]),
  })
  await expect(page.getByRole('alert').filter({ hasText: 'Photo storage is full' })).toBeVisible()
  await expect(page.locator('li[data-photo-id]')).toHaveCount(1)

  page.once('dialog', (d) => void d.accept())
  await page.getByRole('button', { name: 'Delete photo' }).click()
  await expect(page.locator('li[data-photo-id]')).toHaveCount(0)
  await expect(page.getByText(/^You use 0 GB of /)).toBeVisible()
  await choose.setInputFiles(FIXTURE)
  await expect(page.locator('li[data-photo-id]')).toHaveCount(1)
})

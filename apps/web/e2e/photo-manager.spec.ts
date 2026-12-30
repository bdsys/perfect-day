/**
 * E2E: the Photos page as a photo manager (row 156), on a phone. 40 photos over 6 days:
 * scrolling selects nothing, a long press does; delete, restore, add to an entry and send.
 */

import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'
const REPO_ROOT = path.resolve(__dirname, '../../..')
const FILE = fs.readFileSync(path.join(__dirname, 'fixtures/gps.jpg'))

function sql(statement: string) {
  execFileSync(
    'docker',
    ['compose', '-f', 'docker-compose.yml', '-f', 'docker-compose.test.yml', 'exec', '-T',
      'postgres', 'psql', '-U', 'perfectday', '-d', 'perfectday_test', '-v', 'ON_ERROR_STOP=1',
      '-c', statement],
    { cwd: REPO_ROOT, stdio: 'pipe' },
  )
}

async function account(name: string) {
  const email = `e2e-photo-manager-${name.toLowerCase()}-${Date.now()}@example.com`
  const ctx = await playwrightRequest.newContext()
  const reg = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email, password, display_name: name } })
  if (!reg.ok()) throw new Error(`Register failed: ${reg.status()} ${await reg.text()}`)
  const headers = { Authorization: `Bearer ${((await reg.json()) as { access_token: string }).access_token}` }
  async function send<T>(method: string, to: string, data?: object | Buffer): Promise<T> {
    const type: Record<string, string> = Buffer.isBuffer(data) ? { 'Content-Type': 'image/jpeg' } : {}
    const r = await ctx.fetch(`${API}${to}`, { method, headers: { ...headers, ...type }, data })
    if (!r.ok()) throw new Error(`${to}: ${r.status()} ${await r.text()}`)
    return (r.status() === 204 ? undefined : await r.json()) as T
  }
  return { email, send }
}

const overflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
const tile = (page: Page, id: string) => page.locator(`li[data-photo-id="${id}"] button`)
const button = (page: Page, name: string | RegExp) => page.getByRole('button', { name, exact: typeof name === 'string' })

test.use({ viewport: { width: 375, height: 740 }, hasTouch: true })

test('forty photos: select, delete, restore, add to an entry and send', async ({ page }) => {
  test.setTimeout(120_000)
  const [sam, eve] = [await account('Sam'), await account('Eve')]
  const { token } = await sam.send<{ token: string }>('POST', '/v1/friend-links', {})
  await eve.send('POST', '/v1/friend-links/accept', { token })
  const { id: diary } = await sam.send<{ id: string }>('POST', '/v1/diaries', { name: 'Snow Diary', timezone: 'UTC' })
  sql(`UPDATE users SET subscription_tier = 'plus' WHERE email = '${sam.email}'`)
  const { id: zoo } = await sam.send<{ id: string }>('POST', `/v1/diaries/${diary}/entries`, {
    entry_date: '2026-12-14', title: 'Day at the zoo', body_markdown: 'Bears.',
  })
  const ids: string[] = []
  for (let i = 0; i < 40; i++) {
    const { id } = await sam.send<{ id: string }>('POST', '/v1/photos', Buffer.concat([FILE, Buffer.from(`n${i}`)]))
    ids.push(id)
    sql(`UPDATE photos SET taken_at = '2026-12-${String(14 - (i % 6)).padStart(2, '0')} 20:${String(i).padStart(2, '0')}:00+00' WHERE id = '${id}'`)
  }
  await sam.send('POST', `/v1/entries/${zoo}/photos`, { photo_id: ids[0] })

  await page.goto('/login')
  await page.fill('#email', sam.email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/diaries/, { timeout: 15_000 })
  await page.goto('/photos')
  // ids[0], [6], … are of the newest day, [1], [7], … of the one before.
  await expect(page.locator('.photo-day').first()).toHaveAttribute('aria-label', /December 14/)
  await expect(tile(page, ids[0]).locator('img')).toBeVisible()
  expect(await overflow(page)).toBe(0)

  // A finger that moves is a scroll; one that rests selects, and doesn't open the photo too.
  const cdp = await page.context().newCDPSession(page)
  const box = (await tile(page, ids[0]).boundingBox())!
  const at = { x: Math.round(box.x + box.width / 2), y: Math.round(box.y + box.height / 2) }
  const touch = (type: 'touchStart' | 'touchMove' | 'touchEnd', dy = 0) =>
    cdp.send('Input.dispatchTouchEvent', { type, touchPoints: type === 'touchEnd' ? [] : [{ x: at.x, y: at.y + dy }] })
  await touch('touchStart')
  for (const dy of [-15, -40, -80]) await touch('touchMove', dy)
  await page.waitForTimeout(700)
  await touch('touchEnd')
  await expect(page.getByText(/selected/)).toHaveCount(0)
  await page.evaluate(() => window.scrollTo(0, 0))
  await touch('touchStart')
  await page.waitForTimeout(700)
  await touch('touchEnd')
  await expect(page.getByText('1 selected')).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)

  // Five over two days, one of them on an entry; deleted and put back.
  for (const i of [6, 12, 1, 7]) await tile(page, ids[i]).click()
  await expect(page.getByText('5 selected')).toBeVisible()
  await button(page, 'Delete').click()
  await expect(page.getByText('Delete 5 photos? 1 of them is on an entry, and comes off that too. You can restore them for 30 days.')).toBeVisible()
  expect(await overflow(page)).toBe(0)
  await button(page, 'Delete 5 photos').click()
  await expect(page.getByRole('status')).toContainText('Deleted 5 photos.')
  await expect(page.getByRole('status')).toBeInViewport({ ratio: 1 })
  await expect(tile(page, ids[0])).toHaveCount(0)
  await page.getByRole('status').getByRole('link', { name: 'Recently deleted' }).click()
  await expect(page.locator('li[data-photo-id]')).toHaveCount(5)
  await expect(tile(page, ids[0]).locator('img')).toBeVisible()
  await button(page, /^Select all/).click()
  await button(page, 'Restore 5 photos').click()
  await expect(page.getByRole('status')).toHaveText('Restored 5 photos.')
  expect(await overflow(page)).toBe(0)
  const { photos } = await sam.send<{ photos: { id: string }[] }>('GET', `/v1/entries/${zoo}`)
  expect(photos.map((p) => p.id)).toEqual([ids[0]])

  // By keyboard: two photos onto the entry nearest their day.
  await page.goto('/photos')
  await button(page, 'Select').press('Enter')
  for (const i of [6, 12]) await tile(page, ids[i]).press('Enter')
  await button(page, 'Add to entry').press('Enter')
  await button(page, /^Day at the zoo/).press('Enter')
  await expect(page.getByRole('status')).toHaveText('Added 2 photos to Day at the zoo.')

  // And a right click: one to a friend, who has it at once.
  await tile(page, ids[7]).click({ button: 'right' })
  await button(page, 'Send').click()
  await expect(page.getByText(/It can’t be taken back/)).toBeVisible()
  await button(page, 'Send to Eve').click()
  await expect(page.getByRole('status')).toHaveText('Sent 1 photo to Eve.')
  expect(await eve.send<unknown[]>('GET', '/v1/received-photos')).toHaveLength(1)

  // A tap opens a photo again.
  await tile(page, ids[6]).click()
  await expect(page.getByRole('dialog', { name: 'Photo' })).toBeVisible()
})

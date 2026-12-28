/**
 * E2E: photos, a wish list and an invitation to a friend by name (row 147, release 2). Sam picks
 * Kate, who isn't in the diary; her bell tells her, and leads to her photo inbox and the pages.
 */

import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'

async function account(name: string) {
  const email = `e2e-send-friend-${name.toLowerCase()}-${Date.now()}@example.com`
  const ctx = await playwrightRequest.newContext()
  const reg = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email, password, display_name: name } })
  if (!reg.ok()) throw new Error(`Register failed: ${reg.status()} ${await reg.text()}`)
  const headers = { Authorization: `Bearer ${((await reg.json()) as { access_token: string }).access_token}` }
  async function post<T = { id: string }>(path: string, data?: object | Buffer): Promise<T> {
    const type: Record<string, string> = Buffer.isBuffer(data) ? { 'Content-Type': 'image/jpeg' } : {}
    const r = await ctx.post(`${API}/v1${path}`, { headers: { ...headers, ...type }, data })
    if (!r.ok()) throw new Error(`${path}: ${r.status()} ${await r.text()}`)
    return (await r.json()) as T
  }
  return { email, post }
}

async function signIn(page: Page, email: string) {
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/(diaries|feed)/, { timeout: 10_000 })
}

test('a friend picked by name gets photos, a wish list and an invitation', async ({ browser, page }) => {
  const [sam, kate] = [await account('Sam'), await account('Kate')]
  const { token } = await sam.post<{ token: string }>('/friend-links')
  await kate.post('/friend-links/accept', { token })
  const { id: diary } = await sam.post('/diaries', { name: 'Secret Name Diary', timezone: 'UTC' })
  const { id: entry } = await sam.post(`/diaries/${diary}/entries`, { entry_date: '2026-12-01', title: 'Beach day', body_markdown: 'Sand.' })
  const { id: photo } = await sam.post('/photos', fs.readFileSync(path.join(__dirname, 'fixtures/gps.jpg')))
  await sam.post(`/entries/${entry}/photos`, { photo_id: photo })
  const day = new Date(Date.now() + 3 * 86_400_000).toISOString().slice(0, 10)
  const { id: list } = await sam.post(`/diaries/${diary}/wish-lists`, { title: 'Nora turns 6', list_date: day })
  const { id: party } = await sam.post(`/diaries/${diary}/parties`, { title: 'Party at the pool', party_date: day, start_time: '14:00:00' })
  await sam.post(`/wish-lists/${list}/publish`)
  await sam.post(`/parties/${party}/publish`)

  await signIn(page, sam.email)
  await page.goto(`/entries/${entry}`)
  await page.getByRole('button', { name: 'Send photos' }).click()
  await page.getByRole('checkbox', { name: 'Photo 1' }).check()
  await page.getByRole('button', { name: 'Send to Kate' }).click()
  await expect(page.getByText(/^Sent to Kate on /)).toBeVisible()
  for (const address of [`wish-lists/${list}`, `invitations/${party}`]) {
    await page.goto(`/diaries/${diary}/${address}`)
    await page.getByRole('button', { name: 'Send to Kate' }).click()
    await expect(page.getByText('Sent to Kate.')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Send to Kate' })).toHaveCount(0)
  }

  const phone = { viewport: { width: 375, height: 812 }, hasTouch: true, isMobile: true }
  const kates = await (await browser.newContext(phone)).newPage()
  await signIn(kates, kate.email)
  const notice = async (name: RegExp) => {
    await kates.getByRole('button', { name: /^Notices/ }).click()
    await kates.getByRole('link', { name }).click()
  }
  await notice(/^Sam sent you a wish list: 'Nora turns 6'/)
  await kates.waitForURL('**/p/*')
  await expect(kates.getByText('Nora turns 6').first()).toBeVisible()
  await kates.goto('/diaries')
  await notice(/^Sam sent you an invitation: 'Party at the pool'/)
  await kates.waitForURL('**/p/*')
  await expect(kates.getByText('Party at the pool').first()).toBeVisible()
  await kates.goto('/diaries')
  await notice(/^Sam sent you a photo/)
  await kates.waitForURL('**/photo-inbox')
  await expect(kates.getByText(/Sam/).first()).toBeVisible()
  await expect(kates.getByText(/Beach day|Secret Name Diary/)).toHaveCount(0)

  // Removed with new links: the address Kate has stops working.
  await kates.goto('/diaries')
  await notice(/^Sam sent you an invitation/)
  await kates.waitForURL('**/p/*')
  await expect(kates.getByText('Party at the pool').first()).toBeVisible()
  await page.goto('/profile/friends')
  await page.getByRole('button', { name: 'Remove Kate' }).click()
  await page.getByRole('checkbox', { name: /^Also give .*Party at the pool.* new links$/ }).check()
  await page.getByRole('button', { name: 'Remove', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Remove Kate' })).toHaveCount(0)
  await kates.reload()
  await expect(kates.getByText('Party at the pool')).toHaveCount(0)
  await expect(kates.getByText(/link/i).first()).toBeVisible()
})

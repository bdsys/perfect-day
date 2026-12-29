/**
 * E2E: who can see an entry (row 152), on a phone. Sam finds two friends from outside in it, one
 * with a very long name, and closes it to one there and to the other on the diary's Sharing page.
 */

import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'
const LONG = 'Maximiliana-Bernadette Featherstonehaugh-Cholmondeley Junior'

async function account(name: string) {
  const email = `e2e-sees-${Math.random().toString(36).slice(2)}-${Date.now()}@example.com`
  const ctx = await playwrightRequest.newContext()
  async function send<T>(path: string, data?: object, headers = {}): Promise<T> {
    const r = await (data ? ctx.post(`${API}${path}`, { headers, data }) : ctx.get(`${API}${path}`, { headers }))
    if (!r.ok()) throw new Error(`${path}: ${r.status()}`)
    return (r.status() === 204 ? null : await r.json()) as T
  }
  const { access_token } = await send<{ access_token: string }>('/v1/auth/register', { ai_agreement: true, email, password, display_name: name })
  const headers = { Authorization: `Bearer ${access_token}` }
  const { id } = await send<{ id: string }>('/v1/auth/me', undefined, headers)
  return { id, email, send: <T,>(path: string, data?: object) => send<T>(path, data, headers) }
}

const overflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)

test('the owner finds who can see an entry, and closes it to them', async ({ browser }) => {
  const [sam, kate, max] = [await account('Sam'), await account('Kate'), await account(LONG)]
  const { id: diaryId } = await sam.send<{ id: string }>('/v1/diaries', { name: 'Family Diary', timezone: 'UTC' })
  const entries: string[] = []
  for (const [title, day] of [['Beach day', '2026-05-16'], ['Zoo', '2026-05-17']]) {
    const { id } = await sam.send<{ id: string }>(`/v1/diaries/${diaryId}/entries`, { entry_date: day, title, body_markdown: 'Fun.' })
    await sam.send(`/v1/entries/${id}/publish`, {})
    entries.push(id)
  }
  for (const friend of [kate, max]) {
    const { token } = await sam.send<{ token: string }>('/v1/friend-links', {})
    await friend.send('/v1/friend-links/accept', { token })
    for (const id of entries) await sam.send(`/v1/entries/${id}/tags`, { user_id: friend.id })
  }

  const page = await (await browser.newContext({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true })).newPage()
  page.on('dialog', (d) => void d.accept())
  await page.goto('/login')
  await page.fill('#email', sam.email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/diaries$/, { timeout: 15_000 })

  // On the entry.
  await page.goto(`/entries/${entries[0]}`)
  await page.getByRole('button', { name: 'Who can see this: 3 people, 2 from outside the diary' }).tap()
  const removeMax = page.getByRole('button', { name: `Remove ${LONG}` })
  await removeMax.scrollIntoViewIfNeeded()
  await expect(removeMax).toBeInViewport({ ratio: 1 })
  expect(await overflow(page)).toBe(0)
  await page.getByRole('button', { name: 'Remove Kate' }).tap()
  await expect(page.getByRole('button', { name: 'Who can see this: 2 people, 1 from outside the diary' })).toBeVisible()
  await expect(kate.send(`/v1/entries/${entries[0]}`)).rejects.toThrow('404')
  await kate.send(`/v1/entries/${entries[1]}`)

  // On the Sharing page: Kate is left in one entry, the other friend in both.
  await page.getByRole('link', { name: 'Manage sharing' }).tap()
  await page.waitForURL(`**/diaries/${diaryId}/sharing`)
  await expect(page.getByRole('button', { name: 'Kate: 1 entry' })).toBeVisible()
  await page.getByRole('button', { name: `${LONG}: 2 entries` }).tap()
  expect(await overflow(page)).toBe(0)
  await page.getByRole('button', { name: `Remove ${LONG} from all` }).tap()
  await expect(page.getByRole('button', { name: `${LONG}: 2 entries` })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Kate: 1 entry' })).toBeVisible()
  for (const id of entries) await expect(max.send(`/v1/entries/${id}`)).rejects.toThrow('404')
  await kate.send(`/v1/entries/${entries[1]}`)
})

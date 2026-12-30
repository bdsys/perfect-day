/**
 * E2E: which entries have new comments (row 155), on a phone. Kate comments on two of Sam's
 * entries, one of them with a very long title. Opening the diary clears nothing; opening one
 * entry clears that one, and "Mark all as seen" the other. The Diaries page agrees each time.
 */

import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'

async function account(name: string) {
  const email = `e2e-new-talk-${name.toLowerCase()}-${Date.now()}@example.com`
  const ctx = await playwrightRequest.newContext()
  const reg = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email, password, display_name: name } })
  if (!reg.ok()) throw new Error(`Register failed: ${reg.status()} ${await reg.text()}`)
  const { access_token } = (await reg.json()) as { access_token: string }
  const headers = { Authorization: `Bearer ${access_token}` }
  async function send<T>(method: string, path: string, data?: object): Promise<T> {
    const r = await ctx.fetch(`${API}${path}`, { method, headers, data })
    if (!r.ok()) throw new Error(`${path}: ${r.status()} ${await r.text()}`)
    return (r.status() === 204 ? undefined : await r.json()) as T
  }
  return { email, send }
}

const LONG = 'A very long title about everything that happened on the first day of the winter holidays in the snow'

test('a new comment shows on its entry until that entry is opened', async ({ page }) => {
  const [sam, kate] = [await account('Sam'), await account('Kate')]
  const { id: diary } = await sam.send<{ id: string }>('POST', '/v1/diaries', { name: 'Snow Diary', timezone: 'UTC' })
  const entry = async (title: string, entry_date: string) => {
    const { id } = await sam.send<{ id: string }>('POST', `/v1/diaries/${diary}/entries`, { entry_date, title, body_markdown: 'Snow.' })
    await sam.send('POST', `/v1/entries/${id}/publish`)
    return id
  }
  const zoo = await entry('Day at the zoo', '2026-12-14')
  const snow = await entry(LONG, '2026-12-01')
  // Kate is Sam's friend, tagged in both: enough to comment.
  const { token } = await sam.send<{ token: string }>('POST', '/v1/friend-links', {})
  await kate.send('POST', '/v1/friend-links/accept', { token })
  const { friends } = await sam.send<{ friends: { id: string }[] }>('GET', '/v1/friends')
  for (const id of [zoo, snow]) {
    await sam.send('POST', `/v1/entries/${id}/tags`, { user_id: friends[0].id })
    await kate.send('POST', `/v1/entries/${id}/comments`, { body: 'So much fun!' })
  }
  await kate.send('POST', `/v1/entries/${zoo}/comments`, { body: 'And the bears!' })
  await kate.send('PUT', `/v1/entries/${snow}/reaction`, { kind: 'love' })

  await page.setViewportSize({ width: 375, height: 740 })
  await page.goto('/login')
  await page.fill('#email', sam.email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/diaries/, { timeout: 10_000 })
  const onTheCard = async (p: Page, ...parts: string[]) => {
    await p.goto('/diaries')
    const card = p.getByRole('link', { name: /Snow Diary/ })
    await expect(card).toBeVisible()
    await expect(card.locator('.new-tag')).toHaveText(parts)
  }
  await onTheCard(page, '3 new comments', '1 new reaction')

  await page.getByRole('link', { name: /Snow Diary/ }).click()
  const box = page.getByRole('region', { name: 'New since you last looked' })
  await expect(box.getByRole('link')).toHaveCount(2)
  const card = (title: string) => page.locator('.entry-card', { hasText: title })
  await expect(card('Day at the zoo').locator('.new-tag')).toHaveText(['2 new comments'])
  await expect(card(LONG).locator('.new-tag')).toHaveText(['1 new comment', '1 new reaction'])
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0)
  await onTheCard(page, '3 new comments', '1 new reaction') // opening the diary cleared nothing

  await page.goto(`/diaries/${diary}`)
  const seen = page.waitForResponse((r) => r.url().endsWith(`/v1/entries/${zoo}/talk/seen`) && r.ok())
  await box.getByRole('link', { name: /Day at the zoo/ }).click()
  await seen
  await expect(page.getByText('And the bears!')).toBeInViewport()
  await onTheCard(page, '1 new comment', '1 new reaction')

  await page.goto(`/diaries/${diary}`)
  await expect(box.getByRole('link')).toHaveCount(1)
  await expect(card('Day at the zoo').locator('.new-tag')).toHaveCount(0)
  await box.getByRole('button', { name: 'Mark all as seen' }).click()
  await expect(box).toHaveCount(0)
  await expect(card(LONG)).toBeVisible()
  await expect(page.locator('.entry-card .new-tag')).toHaveCount(0)
  await onTheCard(page)
})

/**
 * E2E: the emoji button (row 168). Sam picks one with the mouse in the middle of a comment and one
 * with the keyboard in an entry's title; both are there after saving. The list comes from our own
 * site: opening it asks no other company. On a phone, whose keyboard has emoji, there is no button.
 */
import { test, expect, devices, request as playwrightRequest, type Page } from '@playwright/test'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'

async function setup() {
  const email = `e2e-emoji-${Date.now()}-${Math.floor(Math.random() * 1e6)}@example.com`
  const ctx = await playwrightRequest.newContext()
  async function post(url: string, headers: Record<string, string>, data?: unknown) {
    const r = await ctx.post(`${API}${url}`, { headers, data })
    if (!r.ok()) throw new Error(`POST ${url}: ${r.status()} ${await r.text()}`)
    return (await r.json()) as Record<string, string>
  }
  const { access_token } = await post('/v1/auth/register', {}, { ai_agreement: true, email, password, display_name: 'Sam' })
  const sam = { Authorization: `Bearer ${access_token}` }
  const { id: diaryId } = await post('/v1/diaries', sam, { name: 'Family Diary', timezone: 'UTC' })
  const { id: entryId } = await post(`/v1/diaries/${diaryId}/entries`, sam, {
    entry_date: '2026-05-16', title: 'Zoo day', body_markdown: 'We saw the lions.',
  })
  await post(`/v1/entries/${entryId}/publish`, sam)
  await ctx.dispose()
  return { email, entryId }
}

async function openEntry(page: Page, { email, entryId }: { email: string; entryId: string }) {
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/(feed|diaries)/, { timeout: 15_000 })
  await page.goto(`/entries/${entryId}`)
}

test('an emoji goes where the cursor is, in a comment and in a title', async ({ page, baseURL }) => {
  await openEntry(page, await setup())
  // From here on: the sign-in page may load Google's button.
  const elsewhere: string[] = []
  const ours = [new URL(baseURL!).host, new URL(API).host]
  page.on('request', (r) => {
    const url = new URL(r.url())
    if (url.protocol.startsWith('http') && !ours.includes(url.host)) elsewhere.push(r.url())
  })

  // With the mouse, between two words.
  const comment = page.getByRole('textbox', { name: 'Write a comment' })
  await comment.fill('Good day')
  await comment.evaluate((el: HTMLTextAreaElement) => el.setSelectionRange(4, 4))
  await page.getByRole('button', { name: 'Add an emoji', exact: true }).click()
  await page.getByPlaceholder('Search emoji').fill('party popper')
  await page.locator('[frimousse-emoji]', { hasText: '🎉' }).click()
  await expect(comment).toHaveValue('Good🎉 day')
  await expect(comment).toBeFocused()
  await page.keyboard.type('!') // the cursor is after the emoji
  await expect(comment).toHaveValue('Good🎉! day')
  await page.getByRole('button', { name: 'Send', exact: true }).click()
  await expect(page.getByRole('listitem').getByText('Good🎉! day')).toBeVisible()

  // With the keyboard, in a title nobody has been in: at its end.
  await page.getByRole('button', { name: 'Edit', exact: true }).click()
  await page.getByRole('button', { name: 'Add an emoji to the title' }).focus()
  await page.keyboard.press('Enter')
  await expect(page.getByPlaceholder('Search emoji')).toBeFocused()
  await page.keyboard.type('lion')
  await expect(page.locator('[frimousse-emoji][data-active]')).toHaveText('🦁')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('textbox', { name: 'Title', exact: true })).toHaveValue('Zoo day🦁')
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Zoo day🦁' })).toBeVisible()
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Zoo day🦁' })).toBeVisible()

  expect(elsewhere).toEqual([])
})

test('offline: the page and what was typed stay, and Try again works once back', async ({ page, context }) => {
  await openEntry(page, await setup())
  const comment = page.getByRole('textbox', { name: 'Write a comment' })
  await comment.fill('Half a comment')
  await page.waitForLoadState('networkidle')
  await context.setOffline(true)
  await page.getByRole('button', { name: 'Add an emoji', exact: true }).click()
  await expect(page.getByText('Emoji could not be loaded.')).toBeVisible()
  await expect(comment).toHaveValue('Half a comment')
  await context.setOffline(false)
  await page.getByRole('button', { name: 'Try again' }).click()
  await page.getByPlaceholder('Search emoji').fill('lion')
  await page.locator('[frimousse-emoji]', { hasText: '🦁' }).click()
  await expect(comment).toHaveValue('Half a comment🦁')
})

test('on a phone there is no emoji button', async ({ browser }) => {
  const { viewport, userAgent, isMobile, hasTouch } = devices['Pixel 7']
  const page = await (await browser.newContext({ viewport, userAgent, isMobile, hasTouch })).newPage()
  await openEntry(page, await setup())
  await expect(page.getByRole('textbox', { name: 'Write a comment' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Add an emoji', exact: true })).toBeHidden()
})

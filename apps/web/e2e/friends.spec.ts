/**
 * E2E: friends (row 147). One person makes a link, the other opens it signed out, creates an
 * account and accepts; the bell tells the first, who then shares a diary by name. The used
 * link says the same to a third person as a made-up one.
 */

import { test, expect, request as playwrightRequest } from '@playwright/test'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'

async function account(name: string): Promise<{ email: string; headers: Record<string, string> }> {
  const email = `e2e-friends-${name.toLowerCase()}-${Date.now()}@example.com`
  const ctx = await playwrightRequest.newContext()
  const reg = await ctx.post(`${API}/v1/auth/register`, {
    data: { ai_agreement: true, email, password, display_name: name },
  })
  if (!reg.ok()) throw new Error(`Register failed: ${reg.status()} ${await reg.text()}`)
  const { access_token } = (await reg.json()) as { access_token: string }
  await ctx.dispose()
  return { email, headers: { Authorization: `Bearer ${access_token}` } }
}

test('add a friend with a link, then share a diary by name', async ({ browser, page }) => {
  const sam = await account('Sam')
  const kate = await account('Kate')
  const eve = await account('Eve')
  const ctx = await playwrightRequest.newContext()
  const made = await ctx.post(`${API}/v1/diaries`, { headers: sam.headers, data: { name: 'Family Diary', timezone: 'UTC' } })
  const { id: diaryId } = (await made.json()) as { id: string }
  await ctx.dispose()

  async function signIn(on: typeof page, email: string) {
    await on.fill('#email', email)
    await on.fill('#password', password)
    await on.click('button[type=submit]')
  }

  await page.goto('/login')
  await signIn(page, sam.email)
  await page.waitForURL(/\/diaries/, { timeout: 10_000 })
  await page.goto('/profile')
  await page.getByRole('link', { name: 'Add people, or see who you can share with' }).click()
  await page.getByRole('button', { name: 'Add someone' }).click()
  const link = await page.getByLabel('Friend link').inputValue()
  expect(link).toContain('/s/friend-')

  // Kate opens it signed out: nobody's name yet. Signing in brings her back to it.
  const kates = await (await browser.newContext()).newPage()
  await kates.goto(link)
  await expect(kates.getByText('Somebody wants to add you on Perfect Day.')).toBeVisible()
  await expect(kates.getByText('Sam')).toHaveCount(0)
  await kates.getByRole('link', { name: 'Sign in' }).click()
  await signIn(kates, kate.email)
  await expect(kates.getByText('Sam wants to add you on Perfect Day.')).toBeVisible()
  await kates.getByRole('button', { name: 'Accept' }).click()
  await expect(kates.getByText('You and Sam are friends now.')).toBeVisible()

  // The same link for somebody else, and one that never was.
  const eves = await (await browser.newContext()).newPage()
  await eves.goto('/login')
  await signIn(eves, eve.email)
  await eves.waitForURL(/\/diaries/, { timeout: 10_000 })
  for (const dead of [link, link.replace(/friend-.*/, 'friend-made-up')]) {
    await eves.goto(dead)
    await expect(eves.getByText('This link isn’t working any more. Ask for a new one.')).toBeVisible()
  }

  // Sam is told, and shares the diary by picking the name.
  await page.goto(`/diaries/${diaryId}/sharing`)
  await page.getByRole('button', { name: 'Share with Kate' }).click()
  await expect(page.getByText('Kate · Viewer')).toBeVisible()
  await expect(page.getByText(kate.email)).toHaveCount(0)
  await page.getByRole('button', { name: /^Notices/ }).click()
  await expect(page.getByText('You and Kate are friends now')).toBeVisible()

  // Kate has it at once, and her bell leads there.
  await kates.goto('/diaries')
  await kates.getByRole('button', { name: /^Notices/ }).click()
  await kates.getByRole('link', { name: /Sam shared Family Diary with you/ }).click()
  await kates.waitForURL(`**/diaries/${diaryId}`)

  // No longer friends: gone from the list, and out of the diary.
  await page.goto('/profile/friends')
  await page.getByRole('button', { name: 'Remove Kate' }).click()
  await page.getByRole('group', { name: 'Remove Kate from your friends?' }).getByRole('button', { name: 'Remove' }).click()
  await expect(page.getByText('Nobody yet.', { exact: false })).toBeVisible()
  await kates.reload()
  await expect(kates.getByRole('heading', { name: 'Family Diary' })).toHaveCount(0)
  await kates.goto('/diaries')
  await expect(kates.getByRole('button', { name: /^Notices/ })).toBeVisible()
  await expect(kates.getByText('Family Diary')).toHaveCount(0)
})

/**
 * E2E: the one photo inbox (tracker row 126). A guest's photo and a photo another parent sent
 * wait in the same list, each with its sender (and the guest's with its diary); the header
 * counts both; filing each works and takes it off the count. Someone who only views the diary
 * sees no guest photo and no count. The two old addresses still work.
 *
 * Setup goes through the API; the worker prepares both photos, so the first wait is on the
 * count the header itself uses.
 */

import { test, expect, request as playwrightRequest, type APIRequestContext, type Page } from '@playwright/test'
import path from 'node:path'
import fs from 'node:fs'
import { confirmEmail } from './email'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'
const PHOTO = fs.readFileSync(path.join(__dirname, 'fixtures/sample.jpg'))
const today = new Date().toISOString().slice(0, 10) // the diaries are in UTC

interface Person {
  email: string
  headers: { Authorization: string }
}

async function call<T>(ctx: APIRequestContext, method: 'get' | 'post', url: string, options: object = {}): Promise<T> {
  const r = await ctx[method](`${API}${url}`, options)
  if (!r.ok()) throw new Error(`${method} ${url}: ${r.status()} ${await r.text()}`)
  return (await r.json()) as T
}

async function person(ctx: APIRequestContext, label: string, display_name: string): Promise<Person> {
  const email = `e2e-inbox-${label}-${Date.now()}-${Math.floor(Math.random() * 1e6)}@example.com`
  const { access_token } = await call<{ access_token: string }>(ctx, 'post', '/v1/auth/register', {
    data: { ai_agreement: true, email, password, display_name },
  })
  return { email, headers: { Authorization: `Bearer ${access_token}` } }
}

async function diary(ctx: APIRequestContext, { headers }: Person, name: string): Promise<string> {
  return (await call<{ id: string }>(ctx, 'post', '/v1/diaries', { headers, data: { name, timezone: 'UTC' } })).id
}

const waitingFor = async (ctx: APIRequestContext, { headers }: Person) =>
  (await call<{ waiting_photos: number }>(ctx, 'get', '/v1/feed/summary', { headers })).waiting_photos

async function signIn(page: Page, email: string) {
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 10_000 })
}

test('one inbox: a guest’s photo and another parent’s, counted together and filed as before', async ({ browser, page }) => {
  const ctx = await playwrightRequest.newContext()
  const mum = await person(ctx, 'mum', 'Mum')
  const emma = await diary(ctx, mum, 'Emma')

  // A guest sends one through an "Ask for photos" link.
  const { link } = await call<{ link: { token: string } }>(ctx, 'post', `/v1/diaries/${emma}/photo-requests`, {
    headers: mum.headers, data: { day: today },
  })
  const { secret } = await call<{ secret: string }>(ctx, 'post', `/v1/public/${link.token}/photo-senders`, { data: { name: 'Aunt Jo' } })
  await call(ctx, 'post', `/v1/public/${link.token}/photos`, {
    headers: { 'X-Photo-Secret': secret, 'Content-Type': 'application/octet-stream' }, data: PHOTO,
  })

  // Another parent sends one with "Send photos", and Mum opens the link.
  const sam = await person(ctx, 'sam', 'Sam')
  const entry = await call<{ id: string }>(ctx, 'post', `/v1/diaries/${await diary(ctx, sam, 'Leo')}/entries`, {
    headers: sam.headers, data: { entry_date: today, title: 'Park day', body_markdown: 'At the park.' },
  })
  const photo = await call<{ id: string }>(ctx, 'post', '/v1/photos', {
    headers: { ...sam.headers, 'Content-Type': 'image/jpeg' }, data: PHOTO,
  })
  await call(ctx, 'post', `/v1/entries/${entry.id}/photos`, { headers: sam.headers, data: { photo_id: photo.id } })
  const share = await call<{ url_token: string }>(ctx, 'post', `/v1/entries/${entry.id}/photo-shares`, {
    headers: sam.headers, data: { photo_ids: [photo.id] },
  })
  await call(ctx, 'post', '/v1/photo-shares/claim', { headers: mum.headers, data: { token: share.url_token } })
  await expect.poll(() => waitingFor(ctx, mum), { timeout: 60_000 }).toBe(2)

  // Gran can view Emma's diary, and nothing more.
  const gran = await person(ctx, 'gran', 'Gran')
  await confirmEmail(gran.email)
  const invite = await call<{ token: string }>(ctx, 'post', `/v1/diaries/${emma}/invitations`, {
    headers: mum.headers, data: { email: gran.email, role: 'viewer' },
  })
  await call(ctx, 'post', `/v1/invitations/${invite.token}/accept`, { headers: gran.headers })
  expect(await waitingFor(ctx, gran)).toBe(0)

  // Mum, on a small phone: the count, then the inbox from the menu.
  await page.setViewportSize({ width: 360, height: 740 })
  await signIn(page, mum.email)
  await page.getByRole('button', { name: 'Account menu, 2 photos waiting' }).click()
  await page.getByRole('menuitem', { name: 'Photo inbox, 2 photos waiting' }).click()
  await page.waitForURL('**/photo-inbox')
  const guests = page.getByRole('article').filter({ hasText: 'From Aunt Jo' })
  const sent = page.getByRole('article').filter({ hasText: 'From Sam' })
  await expect(guests).toContainText('For Emma')
  await expect(guests).toContainText('unless you add it')
  await expect(sent).toContainText('Sent to you')
  await expect(sent).toContainText('Stays here until you add or delete it')
  await expect(guests.getByRole('img')).toBeVisible({ timeout: 15_000 })
  await expect(sent.getByRole('img')).toBeVisible({ timeout: 15_000 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360)

  // The old address of the diary's page shows that diary's photo only.
  await page.goto(`/diaries/${emma}/guest-photos`)
  await page.waitForURL(`**/photo-inbox?diary=${emma}`)
  await expect(page.getByText('Only photos for Emma.')).toBeVisible()
  await expect(guests).toHaveCount(1)
  await expect(sent).toHaveCount(0)

  // File each; the count follows.
  await guests.getByRole('button', { name: 'Add to diary' }).click()
  await guests.getByRole('button', { name: /^New entry on / }).click()
  await expect(page.getByText('No photos are waiting.')).toBeVisible({ timeout: 15_000 })
  await expect(page.getByRole('button', { name: 'Account menu, 1 photo waiting' })).toBeVisible()
  await page.getByRole('link', { name: 'Show all photos' }).click()
  await sent.getByRole('button', { name: 'Add to a diary' }).click()
  await expect(sent.getByLabel('Diary')).toHaveValue(emma)
  await sent.getByRole('button', { name: /^New entry on / }).click()
  await expect(page.getByText(/^No photos are waiting\./)).toBeVisible({ timeout: 15_000 })
  await expect(page.getByRole('button', { name: 'Account menu', exact: true })).toBeVisible()
  const entries = await call<unknown[]>(ctx, 'get', `/v1/diaries/${emma}/entries`, { headers: mum.headers })
  expect(entries).toHaveLength(2)

  // Another guest photo arrives. Gran is not told, by the count, the page or the old address.
  await call(ctx, 'post', `/v1/public/${link.token}/photos`, {
    headers: { 'X-Photo-Secret': secret, 'Content-Type': 'application/octet-stream' }, data: PHOTO,
  })
  await expect.poll(() => waitingFor(ctx, mum), { timeout: 60_000 }).toBe(1)
  const granCtx = await browser.newContext()
  const granPage = await granCtx.newPage()
  await granPage.goto('/shared') // signed out: sign in first, then the inbox
  await granPage.waitForURL(/\/login\?next=%2Fphoto-inbox$/)
  await granPage.fill('#email', gran.email)
  await granPage.fill('#password', password)
  await granPage.click('button[type=submit]')
  await granPage.waitForURL('**/photo-inbox')
  await expect(granPage.getByText(/^No photos are waiting\./)).toBeVisible({ timeout: 10_000 })
  await expect(granPage.getByRole('button', { name: 'Account menu', exact: true })).toBeVisible()
  await granPage.goto(`/diaries/${emma}/guest-photos`)
  await expect(granPage.getByRole('alert').filter({ hasText: "You can't review photos on this diary." })).toBeVisible({ timeout: 10_000 })
  await expect(granPage.getByRole('article')).toHaveCount(0)
  await granCtx.close()
  await ctx.dispose()
})

/**
 * E2E: guest photos (piece 3, the phone check). People with no account send the parent
 * photos through an invitation's "Add your photos" section or an "Ask for photos" link.
 * The parent reviews them in the photo inbox (row 126), then adds or deletes each. Location
 * data must never survive: the added photo has no coordinates and its stored bytes carry
 * no GPS or camera make.
 *
 * Setup goes through the API; link paths are read from API responses, so nothing touches
 * the clipboard. The worker prepares uploads asynchronously, so each wait is on what the
 * page or API shows, never a fixed sleep.
 */

import { test, expect, request as playwrightRequest, type Browser, type Page } from '@playwright/test'
import path from 'node:path'
import fs from 'node:fs'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'
const GPS_FIXTURE = path.join(__dirname, 'fixtures/gps.jpg')
const SAMPLE_FIXTURE = path.join(__dirname, 'fixtures/sample.jpg')
const TAKEN_DAY = '2026-11-28' // DateTimeOriginal in gps.jpg

/** Same wording as the app's formatListDate: "Sat 28 Nov". */
function listDate(iso: string): string {
  const parts = new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', weekday: 'short', day: 'numeric', month: 'short' })
    .formatToParts(new Date(`${iso}T00:00:00Z`))
  const get = (t: string) => parts.find((p) => p.type === t)?.value ?? ''
  return `${get('weekday')} ${get('day')} ${get('month')}`
}

function isoDay(offsetDays: number): string {
  return new Date(Date.now() + offsetDays * 86_400_000).toISOString().slice(0, 10) // diary timezone is UTC
}

/** The stored photo must carry no EXIF segment, no GPS sentinel and no camera make. */
function assertNoLocationOrCamera(bytes: Buffer) {
  expect(bytes.includes(Buffer.from('Exif\0\0'))).toBe(false)
  expect(bytes.includes(Buffer.from('GPS-SENTINEL'))).toBe(false)
  expect(bytes.includes(Buffer.from('TestCam'))).toBe(false)
}

interface Owner {
  email: string
  headers: { Authorization: string }
  diaryId: string
}

interface GuestPhotoRow {
  id: string
  sender_name: string
}

async function setupOwner(label: string): Promise<{ ctx: Awaited<ReturnType<typeof playwrightRequest.newContext>>; owner: Owner }> {
  const email = `e2e-guest-photos-${label}-${Date.now()}-${Math.floor(Math.random() * 1e6)}@example.com`
  const ctx = await playwrightRequest.newContext()
  const reg = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email, password, display_name: 'Andrew' } })
  if (!reg.ok()) throw new Error(`Register failed: ${reg.status()} ${await reg.text()}`)
  const headers = { Authorization: `Bearer ${((await reg.json()) as { access_token: string }).access_token}` }
  const diary = await ctx.post(`${API}/v1/diaries`, { headers, data: { name: 'Family Diary', timezone: 'UTC' } })
  if (!diary.ok()) throw new Error(`Create diary failed: ${diary.status()} ${await diary.text()}`)
  const { id: diaryId } = (await diary.json()) as { id: string }
  return { ctx, owner: { email, headers, diaryId } }
}

async function signIn(page: Page, email: string) {
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/diaries/, { timeout: 10_000 })
}

async function publishInvitation(ctx: Awaited<ReturnType<typeof playwrightRequest.newContext>>, owner: Owner, title: string): Promise<string> {
  const party = await ctx.post(`${API}/v1/diaries/${owner.diaryId}/parties`, {
    headers: owner.headers,
    data: { title, party_date: isoDay(0), start_time: '00:00' },
  })
  if (!party.ok()) throw new Error(`Create party failed: ${party.status()} ${await party.text()}`)
  const { id } = (await party.json()) as { id: string }
  const pub = await ctx.post(`${API}/v1/parties/${id}/publish`, { headers: owner.headers })
  if (!pub.ok()) throw new Error(`Publish party failed: ${pub.status()} ${await pub.text()}`)
  const linkPath = ((await pub.json()) as { link: { path: string } }).link.path
  expect(linkPath).toMatch(/^\/p\/.+/)
  return linkPath
}

async function waitForReady(guest: Page, count: number) {
  await expect(guest.getByText('Getting ready…')).toHaveCount(0, { timeout: 60_000 })
  await expect(guest.getByRole('button', { name: 'Delete' })).toHaveCount(count, { timeout: 60_000 })
}

async function guestPage(browser: Browser, linkPath: string) {
  const guestCtx = await browser.newContext()
  const guest = await guestCtx.newPage()
  await guest.goto(linkPath)
  return { guestCtx, guest }
}

test.describe('Guest photos', () => {
  // Proves the byte checks can fail: the raw fixture has all three markers, so a
  // regenerated fixture without them (which would make the checks pass for nothing) fails here.
  test('fixture carries the markers the location checks look for', () => {
    const raw = fs.readFileSync(GPS_FIXTURE)
    expect(raw.includes(Buffer.from('Exif\0\0'))).toBe(true)
    expect(raw.includes(Buffer.from('GPS-SENTINEL-37.7749'))).toBe(true)
    expect(raw.includes(Buffer.from('TestCam'))).toBe(true)
    expect(() => assertNoLocationOrCamera(raw)).toThrow()
  })

  test('(a) invitation photos: a visitor gives a name, sends a photo and gets a private link', async ({ browser }) => {
    const { ctx, owner } = await setupOwner('inv')
    const linkPath = await publishInvitation(ctx, owner, `Lena's party ${Date.now()}`)

    const { guestCtx, guest } = await guestPage(browser, linkPath)
    await expect(guest.getByRole('heading', { name: 'Add your photos' })).toBeVisible({ timeout: 10_000 })
    await guest.getByLabel('Your name for these photos').fill('Aunt Mo')
    await guest.locator('input[type=file]').setInputFiles(GPS_FIXTURE)
    await expect(guest.getByText('Keep this link to see or delete the photos you sent:')).toBeVisible({ timeout: 30_000 })
    await expect(guest.getByText(/\/p\/[^#\s]+#photos=\S+/)).toBeVisible()
    await expect(guest.getByText('Getting ready…')).toHaveCount(0, { timeout: 60_000 })
    await expect(guest.getByRole('button', { name: 'Delete' })).toBeVisible({ timeout: 60_000 })

    await guestCtx.close()
    await ctx.dispose()
  })

  test('(b) review and add: the photo lands on the suggested day with no location', async ({ browser, page }) => {
    const sender = 'Aunt Mo'
    const { ctx, owner } = await setupOwner('rev')
    const title = `Lena's party ${Date.now()}`
    const linkPath = await publishInvitation(ctx, owner, title)
    const token = linkPath.replace(/^\/p\//, '')

    // The guest's photo goes in through the public API; (a) covers the page.
    const made = await ctx.post(`${API}/v1/public/${token}/photo-senders`, { data: { name: sender } })
    if (!made.ok()) throw new Error(`Sender failed: ${made.status()} ${await made.text()}`)
    const { secret } = (await made.json()) as { secret: string }
    const sent = await ctx.post(`${API}/v1/public/${token}/photos`, {
      headers: { 'X-Photo-Secret': secret, 'Content-Type': 'application/octet-stream' },
      data: fs.readFileSync(GPS_FIXTURE),
    })
    if (sent.status() !== 201) throw new Error(`Upload failed: ${sent.status()} ${await sent.text()}`)

    // (b) The owner reviews it.
    await signIn(page, owner.email)
    await page.goto(`/photo-inbox?diary=${owner.diaryId}`)
    await expect(page.getByRole('heading', { name: 'Photo inbox' })).toBeVisible({ timeout: 10_000 })
    const card = page.getByRole('article').filter({ hasText: sender })
    await expect(card).toBeVisible({ timeout: 30_000 })
    await expect(card).toContainText(`Invitation: ${title}`)
    await expect(card).toContainText(`Taken ${listDate(TAKEN_DAY)}`)
    await card.getByRole('button', { name: 'Add to diary' }).click()
    await card.getByRole('button', { name: `New entry on ${listDate(TAKEN_DAY)}` }).click()
    await expect(page.getByRole('article')).toHaveCount(0, { timeout: 15_000 })
    await expect(page.getByText('No photos are waiting.')).toBeVisible()

    // The entry is on the suggested day and shows the photo.
    const list = await ctx.get(`${API}/v1/diaries/${owner.diaryId}/entries?from=${TAKEN_DAY}&to=${TAKEN_DAY}`, { headers: owner.headers })
    expect(list.ok()).toBeTruthy()
    const entries = (await list.json()) as Array<{ id: string }>
    expect(entries).toHaveLength(1)
    const entryId = entries[0].id
    await page.goto(`/entries/${entryId}`)
    await expect(page.locator('ul.photo-grid li')).toHaveCount(1, { timeout: 15_000 })

    // No location survives, in the record or in the stored bytes.
    const entry = await ctx.get(`${API}/v1/entries/${entryId}`, { headers: owner.headers })
    const photos = ((await entry.json()) as { photos: Array<{ id: string; lat: number | null; lon: number | null }> }).photos
    expect(photos).toHaveLength(1)
    expect(photos[0].lat).toBeNull()
    expect(photos[0].lon).toBeNull()
    const bytes = await ctx.get(`${API}/v1/photos/${photos[0].id}?kind=original`, { headers: owner.headers })
    expect(bytes.ok()).toBeTruthy()
    const body = await bytes.body()
    expect(body.length).toBeGreaterThan(1000)
    expect(body.subarray(0, 2).toString('hex')).toBe('ffd8') // a JPEG
    assertNoLocationOrCamera(body)

    // The sender now sees it as kept.
    const { guestCtx, guest } = await guestPage(browser, `${linkPath}#photos=${secret}`)
    await expect(guest.getByText('Kept', { exact: true })).toBeVisible({ timeout: 15_000 })
    await expect(guest.getByRole('button', { name: 'Delete' })).toHaveCount(0)

    await guestCtx.close()
    await ctx.dispose()
  })

  test('(c) ask for photos: two files, delete one, add the other', async ({ browser, page }) => {
    const sender = 'Cousin Ray'
    const { ctx, owner } = await setupOwner('req')
    const yesterday = isoDay(-1)

    // The owner makes a request for yesterday on the page.
    await signIn(page, owner.email)
    await page.goto(`/diaries/${owner.diaryId}/photo-requests`)
    await expect(page.getByRole('heading', { name: 'Ask for photos' })).toBeVisible({ timeout: 10_000 })
    await page.getByLabel('Which day?').fill(yesterday)
    await page.getByRole('button', { name: 'Make link' }).click()
    await expect(page.getByText(/^Works until /)).toBeVisible({ timeout: 10_000 })
    const listed = await ctx.get(`${API}/v1/diaries/${owner.diaryId}/photo-requests`, { headers: owner.headers })
    const linkPath = ((await listed.json()) as Array<{ link: { path: string } }>)[0].link.path
    expect(linkPath).toMatch(/^\/p\/.+/)

    // A visitor with no sign-in sends two photos.
    const { guestCtx, guest } = await guestPage(browser, linkPath)
    await expect(guest.getByRole('heading', { name: 'Andrew asked for your photos' })).toBeVisible({ timeout: 10_000 })
    await expect(guest.getByText(`From ${listDate(yesterday)}`)).toBeVisible()
    await guest.getByLabel('Your name for these photos').fill(sender)
    await guest.locator('input[type=file]').setInputFiles([GPS_FIXTURE, SAMPLE_FIXTURE])
    await expect(guest.getByText('Keep this link to see or delete the photos you sent:')).toBeVisible({ timeout: 30_000 })
    await waitForReady(guest, 2)

    // The owner sees both, deletes one and adds the other.
    await page.goto('/photo-inbox')
    const cards = page.getByRole('article').filter({ hasText: sender })
    await expect(cards).toHaveCount(2, { timeout: 30_000 })
    await expect(cards.first()).toContainText(`Asked for ${listDate(yesterday)}`)
    page.once('dialog', (d) => d.accept())
    await cards.first().getByRole('button', { name: 'Delete' }).click()
    await expect(cards).toHaveCount(1, { timeout: 15_000 })
    await cards.first().getByRole('button', { name: 'Add to diary' }).click()
    await cards.first().getByRole('button', { name: /^New entry on / }).click()
    await expect(page.getByRole('article')).toHaveCount(0, { timeout: 15_000 })
    await expect(page.getByText('No photos are waiting.')).toBeVisible()

    // Exactly one photo reached the diary, and nothing is left in the queue.
    const q = await ctx.get(`${API}/v1/diaries/${owner.diaryId}/guest-photos`, { headers: owner.headers })
    expect(((await q.json()) as { photos: GuestPhotoRow[] }).photos).toHaveLength(0)
    await guest.reload()
    await expect(guest.getByText('Kept', { exact: true })).toHaveCount(1, { timeout: 15_000 })

    await guestCtx.close()
    await ctx.dispose()
  })

  test("(d) the sender's delete takes the photo out of the owner's queue", async ({ browser, page }) => {
    const sender = 'Neighbour Pat'
    const { ctx, owner } = await setupOwner('del')
    const linkPath = await publishInvitation(ctx, owner, `Picnic ${Date.now()}`)

    const { guestCtx, guest } = await guestPage(browser, linkPath)
    await expect(guest.getByRole('heading', { name: 'Add your photos' })).toBeVisible({ timeout: 10_000 })
    await guest.getByLabel('Your name for these photos').fill(sender)
    await guest.locator('input[type=file]').setInputFiles(SAMPLE_FIXTURE)
    await expect(guest.getByText('Keep this link to see or delete the photos you sent:')).toBeVisible({ timeout: 30_000 })
    await waitForReady(guest, 1)

    // The owner's queue has it.
    await expect
      .poll(async () => {
        const r = await ctx.get(`${API}/v1/diaries/${owner.diaryId}/guest-photos`, { headers: owner.headers })
        return ((await r.json()) as { photos: GuestPhotoRow[] }).photos.map((p) => p.sender_name)
      }, { timeout: 30_000 })
      .toEqual([sender])

    // The sender deletes it before the owner acts.
    await guest.getByRole('button', { name: 'Delete' }).click()
    await expect(guest.getByRole('button', { name: 'Delete' })).toHaveCount(0, { timeout: 15_000 })

    await signIn(page, owner.email)
    await page.goto('/photo-inbox')
    await expect(page.getByText('No photos are waiting.')).toBeVisible({ timeout: 15_000 })
    await expect(page.getByRole('article')).toHaveCount(0)
    const r = await ctx.get(`${API}/v1/diaries/${owner.diaryId}/guest-photos`, { headers: owner.headers })
    expect(((await r.json()) as { photos: GuestPhotoRow[] }).photos).toHaveLength(0)

    await guestCtx.close()
    await ctx.dispose()
  })

  test("(e) a lost answer: the photo isn't stored twice (row 163)", async ({ browser, page }) => {
    const sender = 'Uncle Lee'
    const { ctx, owner } = await setupOwner('cut')
    const linkPath = await publishInvitation(ctx, owner, `Garden party ${Date.now()}`)
    const { guestCtx, guest } = await guestPage(browser, linkPath)

    // The API stores the first upload, but its answer never reaches the guest's page.
    let posts = 0
    let firstStatus = 0
    await guest.route(/\/v1\/public\/[^/]+\/photos$/, async (route) => {
      if (route.request().method() !== 'POST') return route.fallback()
      posts += 1
      if (posts > 1) return route.fallback()
      // The body is given again: the browser doesn't show Playwright the bytes of a picked file.
      const answer = await route.fetch({ postData: fs.readFileSync(SAMPLE_FIXTURE) })
      firstStatus = answer.status()
      await route.abort('connectionreset')
    })

    await expect(guest.getByRole('heading', { name: 'Add your photos' })).toBeVisible({ timeout: 10_000 })
    await guest.getByLabel('Your name for these photos').fill(sender)
    await guest.locator('input[type=file]').setInputFiles(SAMPLE_FIXTURE)
    await expect(guest.getByText('Connection lost. Sending photo 1 of 1 again…')).toBeVisible({ timeout: 30_000 })
    await waitForReady(guest, 1)
    await expect(guest.getByRole('alert').filter({ hasText: /./ })).toHaveCount(0)
    expect(firstStatus).toBe(201)
    expect(posts).toBe(2) // the photo, then the question whether it arrived

    await signIn(page, owner.email)
    await page.goto('/photo-inbox')
    await expect(page.getByRole('article').filter({ hasText: sender })).toHaveCount(1, { timeout: 30_000 })
    const r = await ctx.get(`${API}/v1/diaries/${owner.diaryId}/guest-photos`, { headers: owner.headers })
    expect(((await r.json()) as { photos: GuestPhotoRow[] }).photos).toHaveLength(1)

    await guestCtx.close()
    await ctx.dispose()
  })
})

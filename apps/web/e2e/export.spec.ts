/**
 * E2E: "Download my data" (row 159): from Profile, on a phone's width, and again while the
 * account is being closed, which the download doesn't undo.
 */

import fs from 'node:fs'
import path from 'node:path'
import { pathToFileURL } from 'node:url'
import zlib from 'node:zlib'
import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'
const FILE = fs.readFileSync(path.join(__dirname, 'fixtures/gps.jpg'))

test.use({ viewport: { width: 320, height: 740 }, hasTouch: true })

/** The files in a zip, from the header in front of each: our zips have its size there. */
function unzip(body: Buffer): Record<string, Buffer> {
  const found: Record<string, Buffer> = {}
  for (let at = 0; body.readUInt32LE(at) === 0x04034b50; ) {
    const [packed, size] = [body.readUInt32LE(at + 18), body.readUInt16LE(at + 26)]
    const from = at + 30 + size + body.readUInt16LE(at + 28)
    const data = body.subarray(from, from + packed)
    found[body.subarray(at + 30, at + 30 + size).toString()] = body.readUInt16LE(at + 8) === 8 ? zlib.inflateRawSync(data) : data
    at = from + packed
  }
  return found
}

async function download(page: Page, name: string, first = false): Promise<Record<string, Buffer>> {
  const [file] = await Promise.all([
    page.waitForEvent('download'),
    first ? again(page, name, password) : page.getByRole('button', { name: `Download ${name}` }).click(),
  ])
  expect(file.suggestedFilename()).toBe(name)
  return unzip(fs.readFileSync(await file.path()))
}

/** Before the first file, and again after a reload. */
async function again(page: Page, name: string, word: string) {
  await page.getByRole('button', { name: `Download ${name}` }).click()
  await page.getByLabel('Password').fill(word)
  await page.getByRole('button', { name: 'Continue' }).click()
}

async function signIn(page: Page, email: string) {
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
}

test('the data and the photos, also while the account is being closed', async ({ page, browser }) => {
  const email = `e2e-export-${Date.now()}@example.com`
  const ctx = await playwrightRequest.newContext()
  const reg = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email, password, display_name: 'Sam' } })
  const headers = { Authorization: `Bearer ${((await reg.json()) as { access_token: string }).access_token}` }
  const post = async (url: string, data: unknown) => {
    const r = await ctx.post(`${API}${url}`, { headers, data })
    expect(r.ok(), await r.text()).toBe(true)
    return (await r.json()) as { id: string }
  }
  const diary = await post('/v1/diaries', { name: 'Zoë’s Diary', subject_relation: 'child', timezone: 'America/Los_Angeles' })
  const entry = await post(`/v1/diaries/${diary.id}/entries`, {
    entry_date: '2026-12-14', title: 'Swings', body_markdown: 'So high! <script>document.title = "ran"</script>',
  })
  const onIt = await ctx.post(`${API}/v1/photos`, { headers: { ...headers, 'Content-Type': 'image/jpeg' }, data: Buffer.concat([FILE, Buffer.from('2')]) })
  await post(`/v1/entries/${entry.id}/photos`, { photo_id: ((await onIt.json()) as { id: string }).id })
  const photo = await ctx.post(`${API}/v1/photos`, { headers: { ...headers, 'Content-Type': 'image/jpeg' }, data: FILE })
  expect(photo.ok()).toBe(true)

  await signIn(page, email)
  await page.waitForURL(/\/diaries/, { timeout: 15_000 })
  await page.goto('/profile')
  await page.getByRole('link', { name: 'Download my data' }).click()
  await expect(page.getByText('1 entry, 1 photo')).toBeVisible()
  await expect(page.getByText('1 photo, not in a diary of yours')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0)

  await page.getByRole('checkbox', { name: 'CSV' }).check()
  await again(page, 'Perfect Day data.zip', 'not it')
  await expect(page.getByText('That password isn’t right.')).toBeVisible()
  const data = await download(page, 'Perfect Day data.zip', true)
  const all = JSON.parse(data['data.json'].toString())
  expect(all.account.email).toBe(email)
  expect(all.diaries[0].entries[0]).toMatchObject({ day: '2026-12-14', title: 'Swings', status: 'draft' })
  expect(data['csv/entries.csv'].toString()).toContain('Swings')
  await expect(page.getByText('Perfect Day data.zip has started. Look in your browser’s downloads.')).toBeVisible()

  const photos = await download(page, 'Your other photos.zip')
  expect(Object.values(photos)[0].equals(FILE)).toBe(true)
  expect(all.photos.map((p: { file: string }) => `photos/${p.file}`)).toContain(Object.keys(photos)[0])

  // The diary to read, unpacked and opened with the network off.
  const folder = test.info().outputPath('Zoë’s Diary')
  for (const [name, body] of Object.entries(await download(page, 'Zoë’s Diary.zip'))) {
    fs.mkdirSync(path.dirname(path.join(folder, name)), { recursive: true })
    fs.writeFileSync(path.join(folder, name), body)
  }
  const offline = await browser.newContext({ offline: true, viewport: { width: 320, height: 740 } })
  const reader = await offline.newPage()
  const asked: string[] = []
  reader.on('request', (r) => asked.push(r.url()))
  await reader.goto(pathToFileURL(path.join(folder, 'Open this.html')).href)
  await expect(reader.getByRole('heading', { name: 'Zoë’s Diary' })).toBeVisible()
  await expect(reader.getByText('So high! <script>document.title = "ran"</script>')).toBeVisible()
  await expect(reader.getByText('Draft', { exact: true })).toBeVisible()
  const picture = reader.getByRole('img', { name: 'Photo 1 of 1' })
  await picture.scrollIntoViewIfNeeded()
  await expect.poll(() => picture.evaluate((i: HTMLImageElement) => i.naturalWidth)).toBeGreaterThan(0)
  expect(asked.every((url) => url.startsWith('file:'))).toBe(true)
  expect(await reader.title()).toBe('Zoë’s Diary')
  expect(await reader.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0)
  await offline.close()

  await page.goto('/profile')
  await page.getByRole('button', { name: 'Delete account…' }).click()
  await page.getByLabel('Type DELETE to confirm').fill('DELETE')
  await page.getByRole('button', { name: 'Delete my account' }).click()
  await page.waitForURL(/\/login\?deleted=/, { timeout: 10_000 })

  await signIn(page, email)
  const goes = page.getByText(/^Your account will be deleted on /)
  await expect(goes).toBeVisible({ timeout: 10_000 })
  const day = (await goes.textContent())!.slice(0, -1)
  await page.getByRole('link', { name: 'Download my data' }).click()
  await expect(page.getByText(`${day}. Downloading doesn’t change that.`)).toBeVisible()
  const last = await download(page, 'Perfect Day data.zip', true)
  expect(JSON.parse(last['data.json'].toString()).diaries[0].name).toBe('Zoë’s Diary')
  // A reload stays on the page; any other page still says the account is going, on the same day.
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Download my data' })).toBeVisible()
  await page.getByRole('link', { name: 'Restore my account or sign out' }).click()
  await expect(page.getByText(`${day}.`, { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Restore my account' })).toBeVisible()
  await ctx.dispose()
})

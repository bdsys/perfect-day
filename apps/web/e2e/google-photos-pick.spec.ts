/**
 * E2E: add photos from Google Photos (item 14). All API calls are mocked.
 *
 * The entry page opens our own /google-photos/open page in a new tab, and that
 * tab starts the picker session. window.open is stubbed with `page.addInitScript`
 * to record what was opened; the test then plays the other tab's part by making
 * the import appear. A second test drives /google-photos/open itself.
 */

import { test, expect, type Page } from '@playwright/test'
import { AGREED_AT } from './agreed'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const ENTRY_ID = '00000000-0000-4000-8000-000000000014'
const IMPORT_ID = '00000000-0000-4000-8000-0000000000aa'
const PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==',
  'base64',
)

const json = (body: unknown, status = 200) => ({
  status, contentType: 'application/json', body: JSON.stringify(body),
})

function entry(photoIds: string[]) {
  return {
    id: ENTRY_ID, diary_id: '00000000-0000-4000-8000-000000000001',
    entry_date: '2026-05-16', entry_end_date: null, title: 'Park day', body_markdown: 'We went to the park.',
    body_source: 'user', flagged_tokens: null, status: 'draft', created_by: 'manual',
    creation_source: 'manual', published_at: null, deleted_at: null,
    created_at: '2026-11-12T10:00:00Z', updated_at: '2026-11-12T10:00:00Z',
    events: [], rule_matches: [], last_generation: null, enrichments: [],
    suggestion: null, location: null, tz_override: null, can_edit: true,
    photos: photoIds.map((id) => ({
      id, mime_type: 'image/png', bytes: 70, taken_at: null, lat: null, lon: null, source: 'google_photos',
      finalized_at: '2026-11-12T10:01:00Z', created_at: '2026-11-12T10:01:00Z', deleted_at: null, has_thumbnail: true,
    })),
  }
}

async function mockCommon(page: Page) {
  await page.route(`${API}/v1/auth/refresh`, (r) => r.fulfill(json({ access_token: 't' })))
  await page.route(`${API}/v1/auth/me`, (r) => r.fulfill(json({ ai_agreed_at: AGREED_AT, id: 'u', email: 'p@example.com', display_name: null })))
  await page.route(/\/v1\/photos(\/|\?|$)/, (r) =>
    r.request().url().includes('?near=') || r.request().url().endsWith('/v1/photos')
      ? r.fulfill(json([]))
      : r.fulfill({ status: 200, contentType: 'image/png', body: PNG }),
  )
}

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    const w = window as unknown as { __opened: unknown[][] }
    w.__opened = []
    window.open = (...args: unknown[]) => {
      w.__opened.push(args)
      return null // 'noopener' always gives null
    }
  })
})

test('pick, wait, see the notice and photos, dismiss, and it stays gone after reload', async ({ page }) => {
  await mockCommon(page)
  await page.route(`${API}/v1/integrations`, (r) =>
    r.fulfill(json([{ provider: 'google', scopes_granted: [], revoked: false, expires_at: null,
      google_email: 'a@b.com', google_name: null, photos: true }])),
  )

  let pickDone = false
  let dismissed = false
  let started = false
  let listGets = 0
  await page.route(`${API}/v1/entries/${ENTRY_ID}`, (r) =>
    r.fulfill(json(entry(pickDone ? ['p1', 'p2'] : []))),
  )
  await page.route(`${API}/v1/entries/${ENTRY_ID}/photo-imports`, (r) => {
    // The page polls this list. After the start it reports waiting, then copying, then done.
    if (started) {
      listGets += 1
      if (listGets >= 3) pickDone = true
    }
    const status = pickDone ? 'done' : listGets >= 2 ? 'copying' : 'waiting'
    return r.fulfill(json(
      started && !dismissed
        ? [{ id: IMPORT_ID, entry_id: ENTRY_ID, status,
             added_count: pickDone ? 2 : 0, already_there: 0, skipped_videos: pickDone ? 1 : 0, failed_names: [] }]
        : [],
    ))
  })
  await page.route(`${API}/v1/photo-imports/${IMPORT_ID}/dismiss`, (r) => {
    dismissed = true
    return r.fulfill(json({}))
  })

  await page.goto(`/entries/${ENTRY_ID}`)
  await page.getByRole('button', { name: 'Add photos' }).click()
  await page.getByRole('button', { name: 'Search Google Photos for 16 May 2026' }).click()

  await expect(page.getByText('Opening Google Photos in a new tab…')).toBeVisible()
  expect(await page.evaluate(() => (window as unknown as { __opened: unknown[][] }).__opened))
    .toEqual([[`/google-photos/open?entry=${ENTRY_ID}`, '_blank', 'noopener']])

  // The new tab creates the import; the entry page, watching, finds it.
  started = true
  await expect(page.getByText('Waiting for you to finish in Google Photos…')).toBeVisible()

  // Close the panel mid-wait: the page still tracks the import and shows the outcome.
  await page.getByRole('button', { name: 'Add photos' }).click()
  await expect(page.getByText('Waiting for you to finish in Google Photos…')).toBeVisible()

  await expect(page.getByText('2 photos added from Google Photos · 1 video skipped')).toBeVisible({ timeout: 20_000 })
  await expect(page.getByRole('button', { name: 'Remove photo from entry' })).toHaveCount(2)

  await page.getByRole('button', { name: 'Dismiss' }).click()
  await expect(page.getByText(/photos added from Google Photos/)).toHaveCount(0)

  await page.reload()
  await expect(page.getByRole('button', { name: 'Remove photo from entry' })).toHaveCount(2)
  await expect(page.getByText(/photos added from Google Photos/)).toHaveCount(0)
})

test('wrong_account on return shows the account message', async ({ page }) => {
  await mockCommon(page)
  await page.route(`${API}/v1/integrations`, (r) => r.fulfill(json([])))
  await page.route(`${API}/v1/entries/${ENTRY_ID}`, (r) => r.fulfill(json(entry([]))))
  await page.route(`${API}/v1/entries/${ENTRY_ID}/photo-imports`, (r) => r.fulfill(json([])))

  await page.goto(`/entries/${ENTRY_ID}?google=wrong_account&expected=a%40b.com`)
  await expect(page.getByText('Use the Google account you connected for Calendar (a@b.com).')).toBeVisible()
})

test("the new tab starts the session and replaces itself with Google's picker", async ({ page }) => {
  await mockCommon(page)
  let posts = 0
  await page.route(`${API}/v1/entries/${ENTRY_ID}/photo-imports`, (r) => {
    if (r.request().method() !== 'POST') return r.fulfill(json([]))
    posts += 1
    return r.fulfill(json({ id: IMPORT_ID, picker_uri: 'https://photos.google.com/picker/abc', status: 'waiting' }, 201))
  })
  await page.route('https://photos.google.com/**', (r) =>
    r.fulfill({ status: 200, contentType: 'text/html', body: '<p>Google Photos picker</p>' }),
  )

  await page.goto(`/google-photos/open?entry=${ENTRY_ID}`)
  await page.waitForURL('https://photos.google.com/picker/abc/autoclose')
  await expect(page.getByText('Google Photos picker')).toBeVisible()
  expect(posts).toBe(1)
  // Replaced, not pushed: Back never returns to our page (which would start a second session).
  // (history.length is no use here: Playwright's tab starts with an about:blank entry.)
  await page.goBack().catch(() => null)
  expect(page.url()).not.toContain('/google-photos/open')
  expect(posts).toBe(1)
})

test('the new tab explains when Google Photos is not connected', async ({ page }) => {
  await mockCommon(page)
  await page.route(`${API}/v1/entries/${ENTRY_ID}/photo-imports`, (r) =>
    r.fulfill(json({ detail: 'google_photos_not_connected' }, 409)),
  )
  await page.goto(`/google-photos/open?entry=${ENTRY_ID}`)
  // By text: Next.js's route announcer is also role="alert".
  await expect(
    page.getByText("Google Photos isn't connected yet. Close this tab and use Connect Google Photos on the entry."),
  ).toHaveAttribute('role', 'alert')
})

/**
 * E2E: a GIF in a comment (row 149). KLIPY is a stand-in here. Sam searches, picks and sends one;
 * Maya opens the entry and it shows by itself, once it is near the screen (row 158). With her
 * switch off in Profile, her browser asks KLIPY for nothing until she taps Show GIF.
 */
import { test, expect, request as playwrightRequest, type Browser, type Page } from '@playwright/test'
import { confirmEmail } from './email'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'
const DOT = Buffer.from('R0lGODlhAQABAIAAAP8AAP///yH5BAAAAAAALAAAAAABAAEAAAICRAEAOw==', 'base64')

/** Answers for KLIPY and keeps every address it was asked for. */
async function standIn(page: Page) {
  const asked: URL[] = []
  await page.route(/^https:\/\/([a-z0-9-]+\.)*klipy\.com\//, async (route) => {
    const url = new URL(route.request().url())
    asked.push(url)
    expect(route.request().headers().referer).toBeUndefined()
    if (url.host !== 'api.klipy.com') return route.fulfill({ contentType: 'image/gif', body: DOT })
    const slug = url.pathname.endsWith('/search') ? 'happy-dance-43--k6Q7H0SRE' : 'happy-dance-43'
    const picture = { url: 'https://static.klipy.com/ii/dance.webp', width: 220, height: 200 }
    return route.fulfill({
      headers: { 'access-control-allow-origin': '*' },
      json: { result: true, data: { data: [{ type: 'gif', slug, title: 'Happy dance', file: { sm: { webp: picture, jpg: picture } } }] } },
    })
  })
  return asked
}

async function signIn(browser: Browser, email: string) {
  const page = await (await browser.newContext({ viewport: { width: 360, height: 740 } })).newPage()
  const asked = await standIn(page)
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/(feed|diaries)$/, { timeout: 15_000 })
  return { page, asked }
}

test('a GIF is sent, and shows for others by itself, or when tapped if they prefer', async ({ browser }) => {
  test.setTimeout(90_000)
  const stamp = Date.now()
  const emails = { sam: `e2e-gif-sam-${stamp}@example.com`, maya: `e2e-gif-maya-${stamp}@example.com` }
  const ctx = await playwrightRequest.newContext()
  async function post(url: string, headers: Record<string, string>, data?: unknown) {
    const r = await ctx.post(`${API}${url}`, { headers, data })
    if (!r.ok()) throw new Error(`POST ${url}: ${r.status()} ${await r.text()}`)
    return (r.status() === 204 ? {} : await r.json()) as Record<string, string>
  }
  async function register(email: string, display_name: string): Promise<Record<string, string>> {
    const { access_token } = await post('/v1/auth/register', {}, { ai_agreement: true, email, password, display_name })
    return { Authorization: `Bearer ${access_token}` }
  }
  const sam = await register(emails.sam, 'Sam')
  const maya = await register(emails.maya, 'Maya')
  await confirmEmail(emails.maya)
  const { id: diaryId } = await post('/v1/diaries', sam, { name: 'Family Diary', timezone: 'UTC' })
  const { token } = await post(`/v1/diaries/${diaryId}/invitations`, sam, { email: emails.maya, role: 'viewer' })
  await post(`/v1/invitations/${token}/accept`, maya)
  const { id: entryId } = await post(`/v1/diaries/${diaryId}/entries`, sam, {
    entry_date: '2026-05-16', title: 'Swings at the park', body_markdown: Array(60).fill('We spent the morning at the park.').join('\n\n'),
  })
  await post(`/v1/entries/${entryId}/publish`, sam)

  // 1. Sam searches: only the words, the filter and the sizes go, and only then.
  const s = await signIn(browser, emails.sam)
  await s.page.goto(`/entries/${entryId}`)
  await s.page.getByRole('button', { name: 'GIF', exact: true }).click()
  await s.page.getByPlaceholder('Search KLIPY').fill('happy dance')
  expect(s.asked).toHaveLength(0)
  await s.page.getByRole('button', { name: 'Search', exact: true }).click()
  await s.page.getByRole('button', { name: 'Happy dance' }).click()
  await expect(s.page.getByRole('button', { name: 'Remove GIF' })).toBeVisible()
  expect([...s.asked[0].searchParams.keys()].sort()).toEqual(['content_filter', 'format_filter', 'per_page', 'q'])
  await s.page.getByRole('button', { name: 'Send', exact: true }).click()
  await expect(s.page.getByRole('listitem').getByRole('img', { name: 'Happy dance' })).toBeVisible()

  // 2. Maya: far down a long entry nothing is asked of KLIPY; on the way there, it shows.
  const m = await signIn(browser, emails.maya)
  await m.page.goto(`/entries/${entryId}`)
  const button = m.page.getByRole('button', { name: 'Show GIF' })
  const dance = m.page.getByRole('img', { name: 'Happy dance' })
  await expect(button).toBeAttached()
  await m.page.waitForLoadState('networkidle')
  expect(m.asked).toHaveLength(0)
  await button.scrollIntoViewIfNeeded()
  await expect(dance).toBeVisible()
  // The plain name: not the one that says what Sam searched for.
  expect(m.asked[0].searchParams.get('slugs')).toBe('happy-dance-43')
  // 3. Off in Profile: it waits for a tap again.
  await m.page.getByRole('link', { name: 'Profile', exact: true }).last().click()
  const gifs = m.page.getByRole('switch', { name: 'Show GIFs automatically' })
  await expect(gifs).toBeChecked()
  await expect(gifs).toBeInViewport() // the link leads to the switch, not to the top of Profile
  await m.page.reload() // as in a new tab: the switch comes later than the page
  await expect(gifs).toBeInViewport()
  await gifs.click()
  await expect(gifs).not.toBeChecked()
  await expect(gifs).toBeEnabled()
  m.asked.length = 0
  await m.page.goto(`/entries/${entryId}`)
  await button.scrollIntoViewIfNeeded()
  await m.page.waitForLoadState('networkidle')
  expect(m.asked).toHaveLength(0)
  await button.click()
  await expect(dance).toBeVisible()
  for (const { page } of [s, m]) {
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0)
  }
})

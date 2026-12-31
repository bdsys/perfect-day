/**
 * E2E: reactions, comments and the bell (row 122). Grandma, who never gave a name, reacts in
 * the Feed, is asked what to call her, and comments. The owner's bell and diary card count
 * it, and a notice opens the entry at the comment. Ana hears nothing of her own; Grandma hears
 * about Ana's comment. Only the owner may delete Grandma's. A switched-off notice stays away.
 * Nobody but the owner sees an email address, and nothing sticks out on a narrow phone.
 */

import { test, expect, request as playwrightRequest, type Browser, type Page } from '@playwright/test'
import { confirmEmail } from './email'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'
const PHONE = { width: 360, height: 740 }

/** How far the page is wider than the screen; 0 when nothing sticks out. */
const overflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)

async function openSignedIn(browser: Browser, email: string, landsOn: RegExp) {
  const context = await browser.newContext({ viewport: PHONE })
  const page = await context.newPage()
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(landsOn, { timeout: 15_000 })
  return page
}

const bell = (page: Page) => page.getByRole('button', { name: /^Notices/ })
// Profile has a section called Notices too.
const bellList = (page: Page) => page.getByRole('navigation').getByRole('region', { name: 'Notices' })

test('family reacts and comments; the bell tells the right people', async ({ browser }) => {
  test.setTimeout(120_000)
  const stamp = Date.now()
  const emails = {
    owner: `e2e-talk-owner-${stamp}@example.com`,
    grandma: `e2e-talk-grandma-${stamp}@example.com`,
    ana: `e2e-talk-ana-${stamp}@example.com`,
  }

  // Two viewers in the owner's diary, with one published entry, through the API.
  const ctx = await playwrightRequest.newContext()
  async function post(url: string, headers: Record<string, string>, data?: unknown) {
    const r = await ctx.post(`${API}${url}`, { headers, data })
    if (!r.ok()) throw new Error(`POST ${url}: ${r.status()} ${await r.text()}`)
    return (r.status() === 204 ? {} : await r.json()) as Record<string, string>
  }
  async function register(email: string, display_name?: string) {
    const { access_token } = await post('/v1/auth/register', {}, { ai_agreement: true, email, password, display_name })
    return { Authorization: `Bearer ${access_token}` }
  }
  const owner = await register(emails.owner, 'Sam')
  const grandma = await register(emails.grandma)
  const ana = await register(emails.ana, 'Ana')
  // An invite needs a confirmed email (row 127).
  await confirmEmail(emails.grandma)
  await confirmEmail(emails.ana)
  const { id: diaryId } = await post('/v1/diaries', owner, { name: 'Family Diary', timezone: 'UTC' })
  for (const [email, headers] of [[emails.grandma, grandma], [emails.ana, ana]] as const) {
    const { token } = await post(`/v1/diaries/${diaryId}/invitations`, owner, { email, role: 'viewer' })
    await post(`/v1/invitations/${token}/accept`, headers)
  }
  const { id: entryId } = await post(`/v1/diaries/${diaryId}/entries`, owner, {
    entry_date: '2026-05-16', title: 'Swings at the park', body_markdown: 'We spent the morning at the park.',
  })
  await post(`/v1/entries/${entryId}/publish`, owner)

  // Neither Grandma nor Ana is ever sent someone else's address.
  const leaks: string[] = []
  async function watch(page: Page, own: string) {
    const others = Object.values(emails).filter((e) => e !== own)
    page.on('response', async (r) => {
      if (!r.url().startsWith(API)) return
      const text = await r.text().catch(() => '')
      if (others.some((e) => text.includes(e))) leaks.push(`${own}: ${r.url()}`)
    })
  }

  // 1. Grandma reacts in the Feed, is asked for her name once, and comments.
  const gPage = await openSignedIn(browser, emails.grandma, /\/feed$/)
  await watch(gPage, emails.grandma)
  await gPage.reload()
  const card = gPage.getByRole('article')
  // A tap elsewhere puts the choices away.
  await card.getByRole('button', { name: 'React', exact: true }).click()
  await expect(card.getByRole('group', { name: 'Reactions' })).toBeVisible()
  await card.getByText('We spent the morning at the park.').click()
  await expect(card.getByRole('group', { name: 'Reactions' })).toHaveCount(0)
  await card.getByRole('button', { name: 'React', exact: true }).click()
  await card.getByRole('group', { name: 'Reactions' }).getByRole('button', { name: 'Love' }).click()
  await card.getByLabel('What should the family call you?').fill('Grandma Jo')
  await card.getByRole('button', { name: 'Save' }).click()
  await expect(card.getByText('❤️ You')).toBeVisible()
  await card.getByRole('button', { name: '💬 Comment' }).click()
  await card.getByLabel('Write a comment').fill('Look how high she goes!')
  await card.getByRole('button', { name: 'Send' }).click()
  await expect(card.getByRole('listitem')).toContainText('Look how high she goes!')
  await expect(card.getByText('Everyone in Family Diary can see comments and who wrote them.')).toBeVisible()

  // 2. The owner's bell counts both, his diary's card too, and a notice opens the comment.
  const oPage = await openSignedIn(browser, emails.owner, /\/diaries$/)
  await expect(bell(oPage)).toHaveAccessibleName('Notices, 2 new', { timeout: 10_000 })
  await expect(oPage.getByText('1 new comment')).toBeVisible()
  await expect(oPage.getByText('1 new reaction')).toBeVisible()
  await bell(oPage).click()
  await expect(bellList(oPage).getByText("Grandma Jo reacted ❤️ to 'Swings at the park'")).toBeVisible()
  await expect(bell(oPage)).toHaveAccessibleName('Notices')
  await bellList(oPage).getByText("Grandma Jo commented on 'Swings at the park'").click()
  await oPage.waitForURL(new RegExp(`/entries/${entryId}#comment-[0-9a-f-]+$`))
  await expect(oPage.getByText('Look how high she goes!')).toBeInViewport({ timeout: 10_000 })

  // 3. Ana comments; only Grandma's bell says "also". Ana can't delete Grandma's comment.
  const aPage = await openSignedIn(browser, emails.ana, /\/feed$/)
  await watch(aPage, emails.ana)
  await aPage.goto(`/entries/${entryId}`)
  const grandmas = aPage.getByRole('listitem').filter({ hasText: 'Look how high she goes!' })
  await expect(grandmas).toBeVisible({ timeout: 10_000 })
  await expect(grandmas.getByRole('button', { name: 'Delete' })).toHaveCount(0)
  await aPage.getByLabel('Write a comment').fill('She loves it!')
  await aPage.getByRole('button', { name: 'Send' }).click()
  const anas = aPage.getByRole('listitem').filter({ hasText: 'She loves it!' })
  await expect(anas.getByRole('button', { name: 'Delete' })).toBeVisible()
  await expect(bell(aPage)).toHaveAccessibleName('Notices')
  await gPage.reload()
  await expect(bell(gPage)).toHaveAccessibleName('Notices, 1 new', { timeout: 10_000 })
  await bell(gPage).click()
  await expect(bellList(gPage).getByText("Ana also commented on 'Swings at the park'")).toBeVisible()

  // 4. The owner, still on the entry and half-way through a comment of his own: the notice
  // brings Ana's comment in and leaves his words alone.
  await oPage.getByLabel('Write a comment').fill('Half a thought')
  await expect(oPage.getByText('She loves it!')).toHaveCount(0)
  await bell(oPage).click()
  await bellList(oPage).getByText("Ana commented on 'Swings at the park'").click()
  await expect(oPage.getByText('She loves it!')).toBeVisible({ timeout: 10_000 })
  await expect(oPage.getByLabel('Write a comment')).toHaveValue('Half a thought')

  // 5. He deletes Grandma's comment, and it is gone for Ana.
  oPage.on('dialog', (d) => d.accept())
  await oPage.getByRole('listitem').filter({ hasText: 'Look how high she goes!' }).getByRole('button', { name: 'Delete' }).click()
  await expect(oPage.getByText('Look how high she goes!')).toHaveCount(0)
  await aPage.reload()
  await expect(aPage.getByText('She loves it!')).toBeVisible({ timeout: 10_000 })
  await expect(aPage.getByText('Look how high she goes!')).toHaveCount(0)

  // 6. With Reactions off, Ana's reaction rings no bell, and still shows on the entry.
  await oPage.goto('/profile')
  const reactions = oPage.getByRole('switch', { name: 'Reactions' })
  await reactions.click()
  await expect(reactions).not.toBeChecked()
  await expect(reactions).toBeEnabled()
  await aPage.getByRole('button', { name: 'React', exact: true }).click()
  await aPage.getByRole('button', { name: 'Yay' }).click()
  await expect(aPage.getByText('❤️ Grandma Jo · 🎉 You')).toBeVisible()
  await oPage.goto(`/entries/${entryId}`)
  await expect(oPage.getByText('❤️ Grandma Jo · 🎉 Ana')).toBeVisible({ timeout: 10_000 })
  await bell(oPage).click()
  await expect(bellList(oPage).getByText("Ana commented on 'Swings at the park'")).toBeVisible()
  await expect(bellList(oPage).getByText(/reacted/)).toHaveCount(0)
  await expect(bell(oPage)).toHaveAccessibleName('Notices')

  // 7. With her only comment gone, Grandma hears no more of it, until she comments again.
  await gPage.reload()
  await bell(gPage).click()
  await expect(bellList(gPage).getByText(/^Nothing new yet/)).toBeVisible()
  await post(`/v1/entries/${entryId}/comments`, grandma, { body: 'So sweet.' })
  await post(`/v1/entries/${entryId}/comments`, ana, { body: 'Every single time!' })

  // 8. Nothing sticks out on a narrow phone, in light or dark, the open bell included.
  for (const theme of ['light', 'dark']) {
    const r = await ctx.patch(`${API}/v1/auth/me`, { headers: grandma, data: { theme } })
    if (!r.ok()) throw new Error(`Theme: ${r.status()} ${await r.text()}`)
    for (const url of ['/feed', `/entries/${entryId}`, '/profile']) {
      await gPage.goto(url)
      await expect(gPage.locator('html')).toHaveAttribute('data-theme', theme)
      if (url === '/feed') await gPage.getByRole('button', { name: '💬 3 comments' }).click()
      if (url !== '/profile') await expect(gPage.getByText('She loves it!')).toBeVisible({ timeout: 10_000 })
      await bell(gPage).click()
      await expect(bellList(gPage).getByRole('link')).toHaveCount(1)
      expect([url, theme, await overflow(gPage)]).toEqual([url, theme, 0])
      const box = (await bellList(gPage).boundingBox())!
      expect(box.x).toBeGreaterThanOrEqual(0)
      expect(box.x + box.width).toBeLessThanOrEqual(PHONE.width)
    }
  }

  expect(leaks).toEqual([])
  await Promise.all([gPage, oPage, aPage].map((p) => p.context().close()))
  await ctx.dispose()
})

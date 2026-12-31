/**
 * E2E: replies to comments and reactions on them (row 166). Grandma comments, Ana answers her
 * in the Feed on a narrow phone and Sam, the owner, on the entry with the keyboard. Each bell
 * says it once and leads to that reply. Deleting the comment takes the replies along.
 */

import { test, expect, request as playwrightRequest, type Browser, type Page } from '@playwright/test'
import { confirmEmail } from './email'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'

const overflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)

async function openSignedIn(browser: Browser, email: string, landsOn: RegExp, width = 320) {
  const page = await (await browser.newContext({ viewport: { width, height: 740 } })).newPage()
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(landsOn, { timeout: 15_000 })
  return page
}

const bell = (page: Page) => page.getByRole('button', { name: /^Notices/ })
const notice = (page: Page, text: string) =>
  page.getByRole('navigation').getByRole('region', { name: 'Notices' }).getByText(text, { exact: true })

test('the family answers each other under a comment', async ({ browser }) => {
  test.setTimeout(120_000)
  const stamp = Date.now()
  const email = (who: string) => `e2e-replies-${who}-${stamp}@example.com`
  const ctx = await playwrightRequest.newContext()
  async function post(url: string, headers: Record<string, string>, data?: unknown) {
    const r = await ctx.post(`${API}${url}`, { headers, data })
    if (!r.ok()) throw new Error(`POST ${url}: ${r.status()} ${await r.text()}`)
    return (r.status() === 204 ? {} : await r.json()) as Record<string, string>
  }
  async function register(who: string, display_name?: string) {
    const { access_token } = await post('/v1/auth/register', {}, { ai_agreement: true, email: email(who), password, display_name })
    return { Authorization: `Bearer ${access_token}` }
  }
  const owner = await register('owner', 'Sam')
  const { id: diaryId } = await post('/v1/diaries', owner, { name: 'Family Diary', timezone: 'UTC' })
  const family = { grandma: await register('grandma', 'Grandma Jo'), ana: await register('ana') }
  for (const who of ['grandma', 'ana'] as const) {
    await confirmEmail(email(who))
    const { token } = await post(`/v1/diaries/${diaryId}/invitations`, owner, { email: email(who), role: 'viewer' })
    await post(`/v1/invitations/${token}/accept`, family[who])
  }
  const { id: entryId } = await post(`/v1/diaries/${diaryId}/entries`, owner, {
    entry_date: '2026-05-16', title: 'Zoo', body_markdown: 'We saw the otters.',
  })
  await post(`/v1/entries/${entryId}/publish`, owner)
  await post(`/v1/entries/${entryId}/comments`, family.grandma, { body: 'Which one was her favourite?' })

  // 1. Ana, in the Feed on a narrow phone: a reaction on the comment, for which she is asked
  // her name right there, and a reply under it.
  const ana = await openSignedIn(browser, email('ana'), /\/feed$/)
  await ana.getByRole('button', { name: '💬 1 comment' }).click()
  await ana.getByRole('button', { name: 'React to Grandma Jo’s comment' }).click()
  await ana.getByRole('group', { name: 'Reactions' }).getByRole('button', { name: 'Love' }).click()
  await ana.getByLabel('What should the family call you?').fill('Ana')
  for (const name of ['Save', 'Cancel']) {
    const shown = await ana.getByRole('button', { name }).evaluate((b) => {
      const [button, card] = [b.getBoundingClientRect(), b.closest('article')!.getBoundingClientRect()]
      return button.width > 40 && button.right <= card.right
    })
    expect([name, shown]).toEqual([name, true])
  }
  await ana.getByRole('button', { name: 'Save' }).click()
  await expect(ana.getByText('❤️ You')).toBeVisible()
  await ana.getByRole('button', { name: 'Reply to Grandma Jo' }).click()
  const box = ana.getByRole('textbox', { name: 'Reply to Grandma Jo' })
  await expect(box).toBeFocused()
  await box.fill('The smallest one!')
  expect(await overflow(ana)).toBe(0)
  await box.locator('xpath=ancestor::form').getByRole('button', { name: 'Send' }).click()
  const replies = (page: Page) => page.getByRole('list', { name: 'Replies to Grandma Jo' }).getByRole('listitem')
  await expect(replies(ana)).toHaveCount(1)
  await expect(replies(ana)).toContainText('The smallest one!')
  await expect(ana.getByRole('button', { name: '💬 2 comments' })).toBeVisible()
  await expect(ana.getByRole('button', { name: 'Reply to Ana' })).toHaveCount(0)
  expect(await overflow(ana)).toBe(0)

  // 2. Sam's bell leads to the reply. He answers with the keyboard, and the focus stays there.
  const sam = await openSignedIn(browser, email('owner'), /\/diaries$/, 1000)
  await bell(sam).click()
  await notice(sam, "Ana replied to a comment on 'Zoo'").click()
  await sam.waitForURL(new RegExp(`/entries/${entryId}#comment-[0-9a-f-]+$`))
  await expect(replies(sam)).toBeInViewport({ timeout: 10_000 })
  await sam.getByRole('button', { name: 'Reply to Grandma Jo' }).press('Enter')
  await sam.keyboard.type('She waved at it.')
  await sam.keyboard.press('Tab')
  const send = sam.getByRole('button', { name: 'Send' }).first()
  while (!(await send.evaluate((b) => b === document.activeElement))) await sam.keyboard.press('Tab')
  await sam.keyboard.press('Enter')
  await expect(replies(sam)).toHaveCount(2)
  await expect(sam.getByRole('button', { name: 'Reply to Grandma Jo' })).toBeFocused()

  // 3. Each bell says it once: Grandma about her comment, Ana because she replied there too.
  const grandma = await openSignedIn(browser, email('grandma'), /\/feed$/)
  await expect(bell(grandma)).toHaveAccessibleName('Notices, 3 new', { timeout: 10_000 })
  await bell(grandma).click()
  await expect(notice(grandma, "Ana reacted ❤️ to your comment on 'Zoo'")).toBeVisible()
  await expect(notice(grandma, "Ana replied to your comment on 'Zoo'")).toBeVisible()
  await notice(grandma, "Sam replied to your comment on 'Zoo'").click()
  await expect(grandma.getByText('She waved at it.')).toBeInViewport({ timeout: 10_000 })
  expect(await overflow(grandma)).toBe(0)
  await ana.reload()
  await expect(bell(ana)).toHaveAccessibleName('Notices, 1 new', { timeout: 10_000 })
  await bell(ana).click()
  await expect(notice(ana, "Sam also replied to a comment on 'Zoo'")).toBeVisible()

  // 4. Grandma deletes her comment: she is told what goes along, and it is gone for everybody.
  let asked = ''
  grandma.on('dialog', (d) => { asked = d.message(); void d.accept() })
  await grandma.getByRole('button', { name: 'Delete' }).click()
  await expect(grandma.getByText('Which one was her favourite?')).toHaveCount(0)
  expect(asked).toBe('Delete this comment and its 2 replies? This cannot be undone.')
  await sam.reload()
  await expect(sam.getByLabel('Write a comment')).toBeVisible({ timeout: 10_000 })
  await expect(sam.getByText('She waved at it.')).toHaveCount(0)
})

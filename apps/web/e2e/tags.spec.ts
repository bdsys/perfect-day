/**
 * E2E: tagging (row 148). Sam tags Kate, who isn't in the diary: by typing @ on a draft, and from
 * the "With" line on a phone. She finds the published entry in her bell and Feed, comments, and
 * gets nowhere else; taking the tag off closes it.
 */

import { test, expect, request as playwrightRequest, type Page } from '@playwright/test'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'

async function account(name: string) {
  const email = `e2e-tags-${name.toLowerCase()}-${Date.now()}@example.com`
  const ctx = await playwrightRequest.newContext()
  const reg = await ctx.post(`${API}/v1/auth/register`, { data: { ai_agreement: true, email, password, display_name: name } })
  if (!reg.ok()) throw new Error(`Register failed: ${reg.status()} ${await reg.text()}`)
  const { access_token } = (await reg.json()) as { access_token: string }
  const headers = { Authorization: `Bearer ${access_token}` }
  async function post<T>(path: string, data: object): Promise<T> {
    const r = await ctx.post(`${API}${path}`, { headers, data })
    if (!r.ok()) throw new Error(`${path}: ${r.status()} ${await r.text()}`)
    return (await r.json()) as T
  }
  async function get<T>(path: string): Promise<T> {
    const r = await ctx.get(`${API}${path}`, { headers })
    if (!r.ok()) throw new Error(`${path}: ${r.status()}`)
    return (await r.json()) as T
  }
  return { email, get, post }
}

async function signIn(page: Page, email: string) {
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL(/\/(diaries|feed)/, { timeout: 10_000 })
}

async function samAndKate() {
  const [sam, kate] = [await account('Sam'), await account('Kate')]
  const { token } = await sam.post<{ token: string }>('/v1/friend-links', {})
  await kate.post('/v1/friend-links/accept', { token })
  const { id: diaryId } = await sam.post<{ id: string }>('/v1/diaries', { name: 'Secret Name Diary', timezone: 'UTC' })
  const { id: entryId } = await sam.post<{ id: string }>(`/v1/diaries/${diaryId}/entries`, {
    entry_date: '2026-12-01', title: 'Beach day', body_markdown: 'Sand everywhere.',
  })
  return { sam, kate, diaryId, entryId }
}

test('a friend picked with @ gets the published entry, and loses it with the tag', async ({ browser, page }) => {
  const { sam, kate, diaryId, entryId } = await samAndKate()
  await signIn(page, sam.email)
  await page.goto(`/entries/${entryId}`)
  await page.getByRole('button', { name: 'Edit', exact: true }).click()
  const body = page.getByLabel('Body')
  await body.fill('')
  await body.pressSequentially('A castle with @ka')
  const pick = page.getByRole('button', { name: 'Kate', exact: true })
  await expect(pick).toBeVisible() // the friends are asked for at the first "@"
  await body.press('ArrowDown')
  await expect(pick).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(body).toHaveValue('A castle with Kate')
  await expect(body).toBeFocused()
  await page.keyboard.type(' and me')
  await expect(page.getByText('Kate will be tagged when you save.')).toBeVisible()
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByText('With Kate', { exact: true })).toBeVisible()
  await expect(page.getByTestId('entry-body')).toHaveText('A castle with Kate and me')
  await expect(page.getByTestId('entry-body').locator('.tagged-name')).toHaveText('Kate')

  // A draft opens nothing.
  const kates = await (await browser.newContext()).newPage()
  await signIn(kates, kate.email)
  await kates.goto(`/entries/${entryId}`)
  await expect(kates.getByText(/not.found/i)).toBeVisible()

  await page.getByRole('button', { name: 'Publish', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Who can see this: 2 people, 1 from outside the diary' })).toBeVisible()
  await expect(page.getByText(/Kate, who is tagged, sees the comments too\./)).toBeVisible()

  await page.goto(`/diaries/${diaryId}`)
  await expect(page.getByRole('link', { name: /Beach day/ }).getByText('• 1 tagged')).toBeVisible()
  await page.goto(`/entries/${entryId}`)

  await kates.goto('/feed')
  await expect(kates.getByRole('article').locator('.tagged-name')).toHaveText('Kate')
  await expect(kates.getByText(/You’re tagged/)).toBeVisible()
  await kates.getByRole('button', { name: /^Notices/ }).click()
  await kates.getByRole('link', { name: /Sam tagged you in 'Beach day'/ }).click()
  await kates.waitForURL(`**/entries/${entryId}`)
  await expect(kates.getByTestId('entry-body')).toHaveText('A castle with Kate and me')
  await expect(kates.getByText('From Sam')).toBeVisible()
  await expect(kates.getByText('Secret Name Diary')).toHaveCount(0)
  await kates.getByLabel('Write a comment').fill('So much sand!')
  await kates.getByRole('button', { name: 'Send', exact: true }).click()
  await expect(kates.getByText('So much sand!', { exact: true })).toBeVisible()
  await kates.goto(`/diaries/${diaryId}`)
  await expect(kates.getByText('Secret Name Diary')).toHaveCount(0)
  await kates.goto(`/entries/${entryId}`)
  await expect(kates.getByText('So much sand!', { exact: true })).toBeVisible()

  // Sam sees what she said and takes the tag off; her open page closes when she comes back to it.
  await page.reload()
  await expect(page.getByText('So much sand!', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Tag someone' }).click()
  await page.getByRole('button', { name: 'Kate', exact: true }).click()
  await expect(page.getByText('With Kate', { exact: true })).toHaveCount(0)
  await kates.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
  await expect(kates.getByText('Entry not found.')).toBeVisible()
  await expect(kates.getByTestId('entry-body')).toHaveCount(0)
})

test('on a phone: tag from the line, and the friend removes the tag', async ({ browser }) => {
  const phone = { viewport: { width: 375, height: 812 }, hasTouch: true, isMobile: true }
  const { sam, kate, entryId } = await samAndKate()
  await sam.post(`/v1/entries/${entryId}/publish`, {})
  const page = await (await browser.newContext(phone)).newPage()
  await signIn(page, sam.email)
  await page.goto(`/entries/${entryId}`)
  await page.getByRole('button', { name: 'Tag someone' }).tap()
  await page.getByRole('button', { name: 'Kate', exact: true }).tap()
  await expect(page.getByText('With Kate', { exact: true })).toBeVisible()
  const wide = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
  expect(wide).toBeLessThanOrEqual(0)

  // With the keyboard up there is little page left: the names to pick stay in it, for an "@" at
  // the top of a long text and at its end.
  await page.setViewportSize({ width: 375, height: 400 })
  await page.getByRole('button', { name: 'Edit', exact: true }).tap()
  const body = page.getByLabel('Body')
  const pick = page.getByRole('group', { name: 'Tag a friend' }).getByRole('button', { name: 'Kate' })
  for (const [text, key] of [['', 'Home'], ['A line.\n'.repeat(60), 'Control+End']]) {
    await body.fill(text)
    await body.press(key)
    await body.pressSequentially('@ka')
    await expect(pick).toBeInViewport({ ratio: 1 })
    const [name, words] = [await pick.boundingBox(), await body.boundingBox()]
    if (text === '') expect(name!.y + name!.height).toBeLessThanOrEqual(words!.y + 1) // not over the text
    await pick.click({ trial: true }) // nothing lies over it
  }
  await page.getByRole('button', { name: 'Cancel', exact: true }).tap()
  await page.setViewportSize(phone.viewport)

  const kates = await (await browser.newContext(phone)).newPage()
  await signIn(kates, kate.email)
  await kates.goto(`/entries/${entryId}`)
  kates.on('dialog', (d) => void d.accept())
  await kates.getByRole('button', { name: 'Remove my tag' }).tap()
  await kates.waitForURL('**/feed')
  await expect(kates.getByText('Beach day')).toHaveCount(0)
})

test('@ in a comment: tells who was picked, and opens the entry to a friend from outside', async ({ browser, page }) => {
  const { sam, kate, entryId } = await samAndKate()
  await sam.post(`/v1/entries/${entryId}/publish`, {})
  await signIn(page, sam.email)
  await page.goto(`/entries/${entryId}`)
  const comment = page.getByLabel('Write a comment')
  await comment.pressSequentially('Ask @ka')
  await page.getByRole('button', { name: 'Kate will be able to open this entry' }).click()
  await expect(comment).toHaveValue('Ask Kate')
  await expect(page.getByText('Kate will be tagged, and can open this entry with its photos and comments.')).toBeVisible()
  await page.getByRole('button', { name: 'Send', exact: true }).click()
  await expect(page.getByRole('listitem').locator('.tagged-name')).toHaveText('Kate')
  await expect(page.getByText('With Kate', { exact: true })).toBeVisible()

  // She can see it now, so the next one just mentions her.
  await comment.pressSequentially('And again, @ka')
  await page.getByRole('button', { name: 'Kate', exact: true }).click()
  await page.getByRole('button', { name: 'Send', exact: true }).click()
  await expect(page.getByRole('listitem')).toHaveCount(2)

  const kates = await (await browser.newContext({ viewport: { width: 375, height: 812 }, hasTouch: true, isMobile: true })).newPage()
  await signIn(kates, kate.email)
  await kates.getByRole('button', { name: /^Notices/ }).tap()
  await expect(kates.getByRole('link', { name: /Sam tagged you in 'Beach day'/ })).toBeVisible()
  await kates.getByRole('link', { name: /Sam mentioned you in 'Beach day'/ }).tap()
  await kates.waitForURL(`**/entries/${entryId}#comment-*`)
  await expect(kates.getByText('And again, Kate')).toBeVisible()
  // She answers him by name; nobody new is offered to her.
  await kates.getByLabel('Write a comment').pressSequentially('Hi @s')
  await kates.getByRole('group', { name: 'Mention somebody' }).getByRole('button', { name: 'Sam' }).tap()
  await kates.getByRole('button', { name: 'Send', exact: true }).tap()
  await expect(kates.getByRole('listitem').last().locator('.tagged-name')).toHaveText('Sam')
  expect(await kates.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0)
})

test('deleting the comment that tagged somebody says they can still open the entry, and leads to the tag', async ({ page }) => {
  const { sam, kate, entryId } = await samAndKate()
  await sam.post(`/v1/entries/${entryId}/publish`, {})
  const { id: kateId } = await kate.get<{ id: string }>('/v1/auth/me')
  const asks: string[] = []
  page.on('dialog', (d) => { asks.push(d.message()); void d.accept() })
  const stays = 'Kate is still tagged, and can still open this entry.'
  await sam.post(`/v1/entries/${entryId}/comments`, { body: 'Ask Kate', mentions: [{ user_id: kateId, opens: true }] })
  await signIn(page, sam.email)
  const list = page.getByRole('group', { name: 'Who can see this' })
  const remove = list.getByRole('button', { name: 'Remove Kate' })

  // Where an editor's Feed leads to: the entry, with the list of who can see it open.
  await page.goto(`/entries/${entryId}#tags`)
  await expect(remove).toBeVisible()

  // On the entry itself.
  await page.goto('/feed')
  await page.goto(`/entries/${entryId}`)
  await page.getByRole('listitem').getByRole('button', { name: 'Delete', exact: true }).click()
  await expect(page.getByText(stays)).toBeVisible()
  await expect(list).toHaveCount(0)
  await page.getByRole('button', { name: 'Change who is tagged' }).click()
  await expect(remove).toBeInViewport()
  // The line it leads to isn't under the header.
  const line = page.getByRole('button', { name: /^Who can see this/ })
  expect((await line.boundingBox())!.y).toBeGreaterThanOrEqual((await page.locator('.app-header').boundingBox())!.height)
  await remove.click()
  await expect(page.getByText(stays)).toHaveCount(0)
  expect(asks).toEqual([
    `Delete this comment? This cannot be undone. ${stays}`,
    'Kate will no longer be able to open this entry. Anything they saved stays with them.',
  ])
  await expect(kate.get(`/v1/entries/${entryId}`)).rejects.toThrow('404')
})

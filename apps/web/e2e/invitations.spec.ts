/**
 * E2E: invitations (phone check 2). The owner has a published wish list and a
 * published invitation with that list attached. A visitor with no sign-in opens the
 * link, RSVPs Yes (1 adult, 2 children, an allergy note) and gets a private link; a
 * fresh browser opens the private link, changes the answer to Maybe (the count
 * disappears) and claims a list item. A viewer sees the invitation under Coming up
 * and RSVPs signed in. The owner sees both answers, the food note and the claim,
 * then cancels, and the visitor sees "This party is cancelled".
 *
 * Setup goes through the API; the link path is read from the API and the guest's
 * private link from the page, so nothing touches the clipboard.
 */

import { test, expect, request as playwrightRequest } from '@playwright/test'
import { confirmEmail } from './email'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'

test.describe('Invitations', () => {
  test('publish, RSVP by link, change it, RSVP signed in, cancel', async ({ browser, page }) => {
    const stamp = Date.now()
    const ownerEmail = `e2e-party-owner-${stamp}@example.com`
    const viewerEmail = `e2e-party-viewer-${stamp}@example.com`
    const viewerName = 'Grandma Jo'
    const guestName = "Sam's mum"
    const foodNote = `Peanut allergy ${stamp}`
    const partyTitle = `Lena's birthday ${stamp}`
    const itemName = 'Soft blanket'
    const partyDate = new Date(Date.now() + 10 * 86_400_000).toISOString().slice(0, 10) // diary timezone is UTC

    // Owner (with a display name), diary, viewer account.
    const ctx = await playwrightRequest.newContext()
    const reg = await ctx.post(`${API}/v1/auth/register`, {
      data: { ai_agreement: true, email: ownerEmail, password, display_name: 'Andrew' },
    })
    if (!reg.ok()) throw new Error(`Register failed: ${reg.status()} ${await reg.text()}`)
    const headers = { Authorization: `Bearer ${((await reg.json()) as { access_token: string }).access_token}` }
    const diary = await ctx.post(`${API}/v1/diaries`, { headers, data: { name: 'Family Diary', timezone: 'UTC' } })
    if (!diary.ok()) throw new Error(`Create diary failed: ${diary.status()} ${await diary.text()}`)
    const { id: diaryId } = (await diary.json()) as { id: string }

    const inv = await ctx.post(`${API}/v1/diaries/${diaryId}/invitations`, {
      headers,
      data: { email: viewerEmail, role: 'viewer' },
    })
    if (!inv.ok()) throw new Error(`Invite failed: ${inv.status()} ${await inv.text()}`)
    const { token: inviteToken } = (await inv.json()) as { token: string }
    const vreg = await ctx.post(`${API}/v1/auth/register`, {
      data: { ai_agreement: true, email: viewerEmail, password, display_name: viewerName },
    })
    if (!vreg.ok()) throw new Error(`Viewer register failed: ${vreg.status()} ${await vreg.text()}`)
    await confirmEmail(viewerEmail) // an invite needs a confirmed email (row 127)
    const vheaders = { Authorization: `Bearer ${((await vreg.json()) as { access_token: string }).access_token}` }
    const acc = await ctx.post(`${API}/v1/invitations/${inviteToken}/accept`, { headers: vheaders })
    if (!acc.ok()) throw new Error(`Accept failed: ${acc.status()} ${await acc.text()}`)

    // 1. A published wish list with one item, then a published invitation with it attached.
    const wl = await ctx.post(`${API}/v1/diaries/${diaryId}/wish-lists`, {
      headers,
      data: { title: `List ${stamp}`, list_date: partyDate },
    })
    if (!wl.ok()) throw new Error(`Wish list failed: ${wl.status()} ${await wl.text()}`)
    const { id: listId } = (await wl.json()) as { id: string }
    const item = await ctx.post(`${API}/v1/wish-lists/${listId}/items`, { headers, data: { name: itemName } })
    if (!item.ok()) throw new Error(`Add item failed: ${item.status()} ${await item.text()}`)
    const pub = await ctx.post(`${API}/v1/wish-lists/${listId}/publish`, { headers })
    if (!pub.ok()) throw new Error(`Publish list failed: ${pub.status()} ${await pub.text()}`)

    const party = await ctx.post(`${API}/v1/diaries/${diaryId}/parties`, {
      headers,
      data: {
        title: partyTitle,
        party_date: partyDate,
        start_time: '14:00',
        end_time: '16:00',
        place: 'The park by the lake',
        address: '1 Lake Rd, Seattle',
        note: 'Bring a hat',
        wish_list_id: listId,
      },
    })
    if (!party.ok()) throw new Error(`Create party failed: ${party.status()} ${await party.text()}`)
    const { id: partyId } = (await party.json()) as { id: string }
    const ppub = await ctx.post(`${API}/v1/parties/${partyId}/publish`, { headers })
    if (!ppub.ok()) throw new Error(`Publish party failed: ${ppub.status()} ${await ppub.text()}`)
    const linkPath = ((await ppub.json()) as { link: { path: string } }).link.path
    expect(linkPath).toMatch(/^\/p\/.+/)

    // 2. A visitor with no sign-in opens the link.
    const strangerCtx = await browser.newContext()
    const stranger = await strangerCtx.newPage()
    await stranger.goto(linkPath)
    await expect(stranger.getByRole('heading', { name: partyTitle })).toBeVisible({ timeout: 10_000 })
    await expect(stranger.locator('meta[property="og:title"]')).toHaveAttribute('content', /^You're invited: /)
    await expect(stranger.getByText('The park by the lake')).toBeVisible()
    await expect(stranger.getByText('Bring a hat')).toBeVisible()

    // Row 107: directions and the calendar file, which links back to this invitation.
    await expect(stranger.getByText('1 Lake Rd, Seattle')).toBeVisible()
    const directions = new URL((await stranger.getByRole('link', { name: 'Get directions' }).getAttribute('href'))!)
    expect(directions.searchParams.get('destination')).toBe('The park by the lake, 1 Lake Rd, Seattle')
    const icsHref = (await stranger.getByRole('link', { name: 'Add to calendar' }).getAttribute('href'))!
    expect(icsHref).toBe(`${linkPath}/calendar.ics`)
    const ics = await stranger.request.get(icsHref)
    expect(ics.status()).toBe(200)
    expect(ics.headers()['content-type']).toBe('text/calendar; charset=utf-8')
    const icsText = (await ics.text()).replace(/\r\n /g, '')
    expect(icsText).toContain(`SUMMARY:${partyTitle}`)
    expect(icsText).toContain('LOCATION:The park by the lake\\, 1 Lake Rd\\, Seattle')
    expect(icsText).toMatch(/DTSTART:\d{8}T\d{6}Z/)
    expect(icsText).toContain(`URL:https://perfectday.andrewlass.com${linkPath}`)
    await expect(stranger.getByRole('link', { name: 'Add to Google Calendar' })).toHaveAttribute(
      'href', /^https:\/\/calendar\.google\.com\/calendar\/render\?action=TEMPLATE/,
    )
    await expect(stranger.getByRole('listitem').filter({ hasText: itemName })).toBeVisible()

    // 3. RSVP Yes, 1 adult and 2 children, with an allergy note.
    await stranger.getByLabel('Your name').fill(guestName)
    await stranger.getByLabel('Yes', { exact: true }).check()
    await stranger.getByLabel('Adults').fill('1')
    await stranger.getByLabel('Children').fill('2')
    await stranger.getByLabel('Food notes (allergies, anything to know)').fill(foodNote)
    await stranger.getByRole('button', { name: 'Save my answer' }).click()
    await expect(stranger.getByText('3 coming')).toBeVisible({ timeout: 10_000 })
    await expect(stranger.getByText('Keep this link to change or delete your answer:')).toBeVisible()
    const privateText = await stranger.locator('p', { hasText: '#rsvp=' }).innerText()
    const privateLink = privateText.trim()
    expect(privateLink).toMatch(/\/p\/[^#\s]+#rsvp=\S+/)

    // 4. The private link in a fresh context: the answer loads, then change it to Maybe.
    const guestCtx = await browser.newContext()
    const guest = await guestCtx.newPage()
    await guest.goto(privateLink)
    await expect(guest.getByText(`${guestName}: Yes (1 adult, 2 children)`)).toBeVisible({ timeout: 10_000 })
    await expect.poll(() => guest.url()).not.toContain('#rsvp=')
    await expect(guest.getByText('3 coming')).toBeVisible()
    await guest.getByRole('button', { name: 'Change' }).click()
    await guest.getByLabel('Maybe', { exact: true }).check()
    await guest.getByRole('button', { name: 'Save my answer' }).click()
    await expect(guest.getByText(`${guestName}: Maybe`)).toBeVisible({ timeout: 10_000 })
    await expect(guest.getByText('3 coming')).toBeHidden()
    await expect(guest.getByText(/\d+ coming/)).toHaveCount(0)

    // 5. Claim the attached list's item through the invitation.
    const gItem = guest.getByRole('listitem').filter({ hasText: itemName })
    await gItem.getByRole('button', { name: "I'm getting this" }).click()
    const claimForm = guest.getByRole('form', { name: `Claim ${itemName}` })
    await claimForm.getByLabel('Your name').fill(guestName)
    await claimForm.getByRole('button', { name: 'Save' }).click()
    await expect(gItem.getByText("You're getting this")).toBeVisible({ timeout: 10_000 })

    // 6. The viewer sees the invitation under Coming up and answers signed in.
    const viewerCtx = await browser.newContext()
    const viewer = await viewerCtx.newPage()
    await viewer.goto('/login')
    await viewer.fill('#email', viewerEmail)
    await viewer.fill('#password', password)
    await viewer.click('button[type=submit]')
    await viewer.waitForURL(/\/feed$/, { timeout: 10_000 }) // only shared diaries: lands on the Feed
    await viewer.goto(`/diaries/${diaryId}`)
    const comingUp = viewer.getByRole('region', { name: 'Coming up' })
    await expect(comingUp).toBeVisible({ timeout: 10_000 })
    await comingUp.getByRole('link', { name: new RegExp(partyTitle) }).click()
    await viewer.waitForURL(`**/invitations/${partyId}`)
    await viewer.getByLabel('Yes', { exact: true }).check()
    await viewer.getByLabel('Adults').fill('2')
    await viewer.getByRole('button', { name: 'Save my answer' }).click()
    await expect(viewer.getByRole('button', { name: 'Delete my answer' })).toBeVisible({ timeout: 10_000 })

    // 7. The owner sees both answers, the food note and the claim.
    await page.goto('/login')
    await page.fill('#email', ownerEmail)
    await page.fill('#password', password)
    await page.click('button[type=submit]')
    await page.waitForURL(/\/diaries/, { timeout: 10_000 })
    await page.goto(`/diaries/${diaryId}/invitations/${partyId}`)
    const row = (name: string) => page.getByRole('row').filter({ hasText: name })
    await expect(row(guestName)).toContainText('Maybe', { timeout: 10_000 })
    await expect(row(guestName)).toContainText(foodNote)
    await expect(row(viewerName)).toContainText('Yes')
    await page.goto(`/diaries/${diaryId}/wish-lists/${listId}`)
    await expect(
      page.getByRole('listitem').filter({ hasText: itemName }).getByText(guestName, { exact: true }),
    ).toBeVisible({ timeout: 10_000 })

    // 8. Cancel; the visitor with no sign-in sees it is cancelled.
    await page.goto(`/diaries/${diaryId}/invitations/${partyId}`)
    page.once('dialog', (d) => d.accept())
    await page.getByRole('button', { name: 'Cancel party' }).click()
    await expect(page.getByText('This party is cancelled')).toBeVisible({ timeout: 10_000 })
    await stranger.reload()
    await expect(stranger.getByText('This party is cancelled')).toBeVisible({ timeout: 10_000 })

    await viewerCtx.close()
    await guestCtx.close()
    await strangerCtx.close()
    await ctx.dispose()
  })
})

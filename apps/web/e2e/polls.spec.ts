/**
 * E2E: invitation polls (phone check 4). The owner publishes an invitation dated
 * today and adds two questions through the owner page: "Pizza or pasta?" (Pick one)
 * and "Anything we should know?" (Short answer). A visitor with no sign-in answers
 * Yes with Pasta and a short answer, reopens through the private link (Pasta is still
 * picked), switches to Pizza, and the owner then sees the results. A leak check
 * confirms the public page JSON holds none of the guest's answers or name.
 *
 * Setup goes through the API; the link path is read from the API and the guest's
 * private link from the page, so nothing touches the clipboard.
 */

import { test, expect, request as playwrightRequest } from '@playwright/test'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'

test.describe('Invitation polls', () => {
  test('guest answers questions, changes the answer, owner sees results, nothing leaks', async ({ browser, page }) => {
    const stamp = Date.now()
    const ownerEmail = `e2e-poll-owner-${stamp}@example.com`
    const guestName = `Sam mum ${stamp}`
    const answerText = "We'll bring chairs"
    const partyTitle = `Lena's picnic ${stamp}`
    const partyDate = new Date().toISOString().slice(0, 10) // diary timezone is UTC; RSVPs are open on the party day

    const ctx = await playwrightRequest.newContext()
    const reg = await ctx.post(`${API}/v1/auth/register`, {
      data: { ai_agreement: true, email: ownerEmail, password, display_name: 'Andrew' },
    })
    if (!reg.ok()) throw new Error(`Register failed: ${reg.status()} ${await reg.text()}`)
    const headers = { Authorization: `Bearer ${((await reg.json()) as { access_token: string }).access_token}` }
    const diary = await ctx.post(`${API}/v1/diaries`, { headers, data: { name: 'Family Diary', timezone: 'UTC' } })
    if (!diary.ok()) throw new Error(`Create diary failed: ${diary.status()} ${await diary.text()}`)
    const { id: diaryId } = (await diary.json()) as { id: string }

    const party = await ctx.post(`${API}/v1/diaries/${diaryId}/parties`, {
      headers,
      data: { title: partyTitle, party_date: partyDate, start_time: '14:00', end_time: '16:00', place: 'The park' },
    })
    if (!party.ok()) throw new Error(`Create party failed: ${party.status()} ${await party.text()}`)
    const { id: partyId } = (await party.json()) as { id: string }
    const ppub = await ctx.post(`${API}/v1/parties/${partyId}/publish`, { headers })
    if (!ppub.ok()) throw new Error(`Publish party failed: ${ppub.status()} ${await ppub.text()}`)
    const linkPath = ((await ppub.json()) as { link: { path: string } }).link.path
    expect(linkPath).toMatch(/^\/p\/.+/)
    const publicToken = linkPath.replace(/^\/p\//, '')

    // 1. The owner adds both questions on the invitation page.
    await page.goto('/login')
    await page.fill('#email', ownerEmail)
    await page.fill('#password', password)
    await page.click('button[type=submit]')
    await page.waitForURL(/\/diaries/, { timeout: 10_000 })
    await page.goto(`/diaries/${diaryId}/invitations/${partyId}`)
    await expect(page.getByRole('heading', { name: 'Questions for guests' })).toBeVisible({ timeout: 10_000 })

    await page.getByRole('button', { name: 'Add a question' }).click()
    const form = page.getByRole('form', { name: 'Question form' })
    await form.getByLabel('Question', { exact: true }).fill('Pizza or pasta?')
    await form.getByRole('textbox', { name: 'Choice 1' }).fill('Pizza')
    await form.getByRole('textbox', { name: 'Choice 2' }).fill('Pasta')
    await form.getByRole('button', { name: 'Save question' }).click()
    await expect(page.getByText(/Pizza or pasta\? \(Pick one: Pizza, Pasta\)/)).toBeVisible({ timeout: 10_000 })

    await page.getByRole('button', { name: 'Add a question' }).click()
    await form.getByLabel('Question', { exact: true }).fill('Anything we should know?')
    await form.getByLabel('Kind').selectOption('text')
    await form.getByRole('button', { name: 'Save question' }).click()
    await expect(page.getByText(/Anything we should know\? \(Short answer\)/)).toBeVisible({ timeout: 10_000 })

    // 2. A visitor with no sign-in answers Yes, Pasta and a short answer.
    const strangerCtx = await browser.newContext()
    const stranger = await strangerCtx.newPage()
    await stranger.goto(linkPath)
    await expect(stranger.getByRole('heading', { name: partyTitle })).toBeVisible({ timeout: 10_000 })
    await stranger.getByLabel('Your name', { exact: true }).fill(guestName)
    // Questions show only for Yes or Maybe.
    await stranger.getByLabel('No', { exact: true }).check()
    await expect(stranger.getByRole('radiogroup', { name: 'Pizza or pasta?' })).toHaveCount(0)
    await stranger.getByLabel('Yes', { exact: true }).check()
    await stranger.getByRole('radiogroup', { name: 'Pizza or pasta?' }).getByLabel('Pasta').check()
    await stranger.getByLabel('Anything we should know?').fill(answerText)
    await stranger.getByRole('button', { name: 'Save my answer' }).click()
    await expect(stranger.getByText('Keep this link to change or delete your answer:')).toBeVisible({ timeout: 10_000 })
    // Their own answers show straight away, without tapping Change.
    await expect(stranger.getByText('Pizza or pasta?: Pasta')).toBeVisible()
    await expect(stranger.getByText(`Anything we should know?: ${answerText}`)).toBeVisible()
    const privateLink = (await stranger.locator('p', { hasText: '#rsvp=' }).innerText()).trim()
    expect(privateLink).toMatch(/\/p\/[^#\s]+#rsvp=\S+/)

    // 3. The private link in a fresh context: Pasta is still picked; switch to Pizza.
    const guestCtx = await browser.newContext()
    const guest = await guestCtx.newPage()
    await guest.goto(privateLink)
    await expect(guest.getByText(guestName)).toBeVisible({ timeout: 10_000 })
    await expect(guest.getByText('Pizza or pasta?: Pasta')).toBeVisible()
    await guest.getByRole('button', { name: 'Change' }).click()
    const group = guest.getByRole('radiogroup', { name: 'Pizza or pasta?' })
    await expect(group.getByLabel('Pasta')).toBeChecked()
    await expect(guest.getByLabel('Anything we should know?')).toHaveValue(answerText)
    await group.getByLabel('Pizza').check()
    await guest.getByRole('button', { name: 'Save my answer' }).click()
    await expect(guest.getByRole('button', { name: 'Change' })).toBeVisible({ timeout: 10_000 })
    await guest.reload()
    await guest.getByRole('button', { name: 'Change' }).click()
    await expect(guest.getByRole('radiogroup', { name: 'Pizza or pasta?' }).getByLabel('Pizza')).toBeChecked({
      timeout: 10_000,
    })

    // 4. The owner reloads and sees the results.
    await page.reload()
    await expect(page.getByText(`Pizza · 1: ${guestName}`)).toBeVisible({ timeout: 10_000 })
    await expect(page.getByText('Pasta · 0', { exact: true })).toBeVisible()
    await expect(page.getByText(`${guestName}: ${answerText}`)).toBeVisible()

    // 5. Leak check: the public page JSON, as a bare request fetches it (the page
    // fetches it on the server) and the signed-out page itself, holds neither the answer nor the guest's name.
    const leakCtx = await browser.newContext()
    const leak = await leakCtx.newPage()
    await leak.goto(linkPath) // the page fetches the public JSON on the server, so read the page and the API
    await expect(leak.getByRole('heading', { name: partyTitle })).toBeVisible({ timeout: 10_000 })
    const pageHtml = await leak.content()
    const bare = await playwrightRequest.newContext()
    const bareResp = await bare.get(`${API}/v1/public/${publicToken}`)
    expect(bareResp.ok()).toBeTruthy()
    const bareBody = await bareResp.text()
    expect(bareBody).toContain('Pizza or pasta?') // the questions themselves are public
    for (const body of [pageHtml, bareBody]) {
      expect(body).not.toContain(answerText)
      expect(body).not.toContain('bring chairs') // the page HTML escapes the apostrophe
      expect(body).not.toContain(guestName)
    }

    await bare.dispose()
    await leakCtx.close()
    await guestCtx.close()
    await strangerCtx.close()
    await ctx.dispose()
  })
})

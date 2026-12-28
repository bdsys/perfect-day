/**
 * E2E: the first email release (row 127). Links are read from the dev mailbox, as the
 * person would read them in their inbox:
 * - sign-up asks to confirm the email; the confirm link makes the reminder go away;
 * - someone who signs up from an invite can't open it until they confirm, and the sign-up
 *   email's link brings them back to it;
 * - "Forgot password" mails a reset link; the new password signs in, the old one doesn't,
 *   and the other browser is signed out;
 * - deleting an account mails a link that restores it: opening it changes nothing, the
 *   button does, and the person then signs in as usual (row 49). "Forgot password" mails
 *   that person another such link, and its page says the same as to anyone;
 * - the Saturday round-up is built for a keeper and a viewer, names no diary, and its
 *   unsubscribe link turns the Profile switch off.
 */

import { test, expect, request as playwrightRequest, type APIRequestContext, type Browser, type Page } from '@playwright/test'
import { confirmEmail, confirmLink, linkIn, newestMail, queueRoundup } from './email'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const password = 'Password1!'

type Headers = { Authorization: string }

async function post(ctx: APIRequestContext, url: string, headers: Headers | Record<string, never>, data?: unknown) {
  const r = await ctx.post(`${API}${url}`, { headers, data })
  if (!r.ok()) throw new Error(`POST ${url}: ${r.status()} ${await r.text()}`)
  return (r.status() === 204 ? {} : await r.json()) as Record<string, string>
}

async function register(ctx: APIRequestContext, email: string, display_name?: string): Promise<Headers> {
  const { access_token } = await post(ctx, '/v1/auth/register', {}, { ai_agreement: true, email, password, display_name })
  return { Authorization: `Bearer ${access_token}` }
}

async function userId(ctx: APIRequestContext, headers: Headers): Promise<string> {
  const r = await ctx.get(`${API}/v1/auth/me`, { headers })
  if (!r.ok()) throw new Error(`GET /v1/auth/me: ${r.status()} ${await r.text()}`)
  return ((await r.json()) as { id: string }).id
}

async function signIn(browser: Browser, email: string, pass = password): Promise<Page> {
  const page = await (await browser.newContext()).newPage()
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', pass)
  await page.click('button[type=submit]')
  return page
}

/** 'mom@example.com' as the app shows it: 'm•••@example.com'. */
const masked = (email: string) => `${email[0]}•••@${email.split('@')[1]}`

test.describe('Email', () => {
  test('sign up, the reminder, the confirm link, no reminder', async ({ page, browser }) => {
    const email = `e2e-confirm-${Date.now()}@example.com`

    await page.goto('/register')
    await page.fill('#email', email)
    await page.fill('#password', password)
    await page.getByRole('checkbox').check() // the AI agreement, required (row 112)
    await page.getByRole('button', { name: 'Create account' }).click()
    await page.waitForURL((url) => !url.pathname.startsWith('/register'), { timeout: 10_000 })

    await page.goto('/diaries')
    const reminder = page.getByText(`Confirm your email: we sent a link to ${masked(email)}.`)
    await expect(reminder).toBeVisible({ timeout: 10_000 })

    // The link in the email, opened in the same browser.
    const link = await confirmLink(email)
    expect(link).toMatch(/^http:\/\/localhost:3000\/confirm\/[A-Za-z0-9_-]+$/)
    await page.goto(link)
    await expect(page.getByText('Email confirmed.')).toBeVisible({ timeout: 10_000 })

    await page.goto('/diaries')
    // Signed in and loaded (the list needs the account), with no reminder.
    await expect(page.getByText('No diaries yet. Create your first one above.')).toBeVisible({ timeout: 10_000 })
    await expect(reminder).toHaveCount(0)

    // Opened again by the same person, already confirmed: still a success, not an error.
    await page.goto(link)
    await expect(page.getByText('Email confirmed.')).toBeVisible({ timeout: 10_000 })
    await expect(page.getByText('This link has already been used or has expired.')).toHaveCount(0)

    // Single use: signed out, the same link again says so.
    const other = await (await browser.newContext()).newPage()
    await other.goto(link)
    await expect(other.getByText('This link has already been used or has expired.')).toBeVisible({ timeout: 10_000 })
    await other.context().close()
  })

  test('signing up from an invite: confirm first, and the link comes back to it', async ({ browser }) => {
    const stamp = Date.now()
    const ownerEmail = `e2e-mail-owner-${stamp}@example.com`
    const momEmail = `e2e-mail-mom-${stamp}@example.com`
    const diaryName = `Family Diary ${stamp}`

    const ctx = await playwrightRequest.newContext()
    const owner = await register(ctx, ownerEmail, 'Andrew')
    const { id: diaryId } = await post(ctx, '/v1/diaries', owner, { name: diaryName, timezone: 'UTC' })
    const { token: invite } = await post(ctx, `/v1/diaries/${diaryId}/invitations`, owner, { email: momEmail, role: 'viewer' })
    await ctx.dispose()

    // Mom opens the invite signed out and creates her account from it.
    const mom = await (await browser.newContext()).newPage()
    await mom.goto(`/invite/${invite}`)
    await mom.getByRole('link', { name: 'Create an account' }).click()
    await mom.waitForURL(/\/register\?next=/)
    await mom.fill('#email', momEmail)
    await mom.fill('#password', password)
    await mom.getByRole('checkbox').check() // the AI agreement, required (row 112)
    await mom.getByRole('button', { name: 'Create account' }).click()

    // Back on the invite, it says her sign-up link is on its way (R23), names who invited
    // her, and hides the diary's name.
    await mom.waitForURL(`**/invite/${invite}`, { timeout: 10_000 })
    await expect(mom.getByText(`We sent a link to ${masked(momEmail)}. Open it to see this diary.`)).toBeVisible({
      timeout: 10_000,
    })
    await expect(mom.getByText('Andrew invited you.')).toBeVisible()
    await expect(mom.getByRole('button', { name: 'Send it again' })).toBeVisible()
    await expect(mom.getByText(diaryName)).toHaveCount(0)
    await expect(mom.getByRole('button', { name: 'Open diary' })).toHaveCount(0)

    // Her sign-up email's link confirms and brings her back to the invite, which now opens.
    const link = await confirmLink(momEmail)
    expect(link).toContain(`?next=${encodeURIComponent(`/invite/${invite}`)}`)
    await mom.goto(link)
    await mom.waitForURL(`**/invite/${invite}`, { timeout: 10_000 })
    await mom.getByRole('button', { name: 'Open diary' }).click()
    await mom.waitForURL(`**/diaries/${diaryId}`, { timeout: 10_000 })
    await mom.context().close()
  })

  test('forgot password: the reset link sets a new one and signs the other browser out', async ({ browser }) => {
    const email = `e2e-reset-${Date.now()}@example.com`
    const newPassword = 'Another-pass-2'
    const ctx = await playwrightRequest.newContext()
    const headers = await register(ctx, email)
    await post(ctx, '/v1/diaries', headers, { name: 'Family Diary', timezone: 'UTC' })
    await ctx.dispose()

    // Signed in on another device, not yet confirmed. Keep the pass (access token) its
    // sign-in handed out: the reset must stop it at once, not when it expires 15 minutes on.
    const old = await (await browser.newContext()).newPage()
    const oldLogin = old.waitForResponse((r) => r.url().endsWith('/v1/auth/login') && r.request().method() === 'POST')
    await old.goto('/login')
    await old.fill('#email', email)
    await old.fill('#password', password)
    await old.click('button[type=submit]')
    const oldToken: string = (await (await oldLogin).json()).access_token
    await old.waitForURL(/\/diaries/, { timeout: 10_000 })
    const api = await playwrightRequest.newContext()
    const me = () => api.get(`${API}/v1/auth/me`, { headers: { Authorization: `Bearer ${oldToken}` } })
    expect((await me()).status()).toBe(200)
    await expect(old.getByText(`Confirm your email: we sent a link to ${masked(email)}.`)).toBeVisible({ timeout: 10_000 })

    const page = await (await browser.newContext()).newPage()
    await page.goto('/login')
    await page.getByRole('link', { name: 'Forgot password?' }).click()
    await page.waitForURL('**/forgot')
    await page.fill('#email', email)
    await page.getByRole('button', { name: 'Send the link' }).click()
    await expect(page.getByText("If there's an account for that address, we've sent a link. Read the email for details.")).toBeVisible({
      timeout: 10_000,
    })

    const link = linkIn(await newestMail(email, 'password_reset'), '/reset/')
    expect(link).toMatch(/^http:\/\/localhost:3000\/reset\/[A-Za-z0-9_-]+$/)
    await page.goto(link)
    await page.fill('#password', newPassword)
    await page.getByRole('button', { name: 'Save password' }).click()
    // Signed in, and the reset confirmed the email.
    await page.waitForURL(/\/diaries/, { timeout: 10_000 })
    await expect(page.getByText('Family Diary').first()).toBeVisible({ timeout: 10_000 })
    await expect(page.getByText('Confirm your email:')).toHaveCount(0)

    // The link is used up.
    await page.goto(link)
    await page.fill('#password', 'Third-pass-3')
    await page.getByRole('button', { name: 'Save password' }).click()
    await expect(page.getByText('This link has already been used or has expired.')).toBeVisible({ timeout: 10_000 })
    await page.context().close()

    // The new password signs in; the old one doesn't.
    const fresh = await signIn(browser, email, newPassword)
    await fresh.waitForURL(/\/diaries/, { timeout: 10_000 })
    await fresh.context().close()
    const stale = await signIn(browser, email, password)
    await expect(stale.locator('.error-message')).toBeVisible({ timeout: 10_000 })
    expect(new URL(stale.url()).pathname).toBe('/login')
    await stale.context().close()

    // The other browser's pass stopped working the moment the password changed...
    expect((await me()).status()).toBe(401)
    await api.dispose()
    // ...and its next page load finds its session ended.
    await old.reload()
    await old.waitForURL(/\/login/, { timeout: 10_000 })
    await old.context().close()
  })

  test('a deleted account: the emailed link restores it, and signing in is still needed', async ({ page, browser }) => {
    const stamp = Date.now()
    const email = `e2e-restore-${stamp}@example.com`
    const diaryName = `Emma's diary ${stamp}`
    const ctx = await playwrightRequest.newContext()
    const headers = await register(ctx, email, 'Andrew')
    await post(ctx, '/v1/diaries', headers, { name: diaryName, timezone: 'UTC' })
    await confirmEmail(email)

    await page.goto('/login')
    await page.fill('#email', email)
    await page.fill('#password', password)
    await page.click('button[type=submit]')
    await page.waitForURL(/\/diaries/, { timeout: 10_000 })
    await page.goto('/profile')
    await page.getByRole('button', { name: 'Delete account…' }).click()
    await page.getByLabel('Type DELETE to confirm').fill('DELETE')
    await page.getByRole('button', { name: 'Delete my account' }).click()
    await page.waitForURL(/\/login\?deleted=.+&emailed=1$/, { timeout: 10_000 })
    await expect(page.getByText("or use the link we're emailing you.")).toBeVisible()

    const mail = await newestMail(email, 'account_restore')
    expect(mail.subject).toBe('Your Perfect Day account is set to be deleted')
    for (const secret of ['Emma', 'Andrew', diaryName]) {
      expect(mail.subject).not.toContain(secret)
      expect(mail.text_body).not.toContain(secret)
    }
    const first = linkIn(mail, '/restore/')

    // The email is lost: Forgot password sends another link. The page doesn't say so.
    await page.goto('/forgot')
    await page.fill('#email', email)
    await page.getByRole('button', { name: 'Send the link' }).click()
    await expect(page.getByText("If there's an account for that address, we've sent a link.")).toBeVisible({ timeout: 10_000 })
    const link = linkIn(await newestMail(email, 'account_restore'), '/restore/')
    expect(link).toMatch(/^http:\/\/localhost:3000\/restore\/[A-Za-z0-9_-]+$/)
    expect(link).not.toBe(first)

    // Opened on another device, signed out. Opening alone leaves the account as it was.
    const other = await (await browser.newContext()).newPage()
    const response = await other.goto(link)
    expect(response?.headers()).toMatchObject({
      'cache-control': 'no-store',
      'referrer-policy': 'no-referrer',
      'x-robots-tag': 'noindex, nofollow',
    })
    const restore = other.getByRole('button', { name: 'Restore my account' })
    await expect(restore).toBeVisible({ timeout: 10_000 })
    const { access_token } = await post(ctx, '/v1/auth/login', {}, { email, password })
    const me = await ctx.get(`${API}/v1/auth/me`, { headers: { Authorization: `Bearer ${access_token}` } })
    expect(((await me.json()) as { deletion_scheduled_for: string | null }).deletion_scheduled_for).not.toBeNull()

    await restore.click()
    await expect(other.getByText('Your account is restored.')).toBeVisible({ timeout: 10_000 })
    // Not signed in by the link: the person signs in, and the diary is there.
    await other.getByRole('link', { name: 'Sign in' }).click()
    await other.fill('#email', email)
    await other.fill('#password', password)
    await other.click('button[type=submit]')
    await other.waitForURL(/\/diaries/, { timeout: 10_000 })
    await expect(other.getByText(diaryName).first()).toBeVisible({ timeout: 10_000 })
    await other.context().close()
    await ctx.dispose()

    // Used up, and the first email's link with it.
    for (const used of [link, first]) {
      const again = await (await browser.newContext()).newPage()
      await again.goto(used)
      await again.getByRole('button', { name: 'Restore my account' }).click()
      await expect(again.getByText('This link has already been used or has expired.')).toBeVisible({ timeout: 10_000 })
      await again.context().close()
    }
  })

  test('the round-up for a keeper and a viewer; its unsubscribe link turns the switch off', async ({ browser }) => {
    test.setTimeout(90_000)
    const stamp = Date.now()
    const ownerEmail = `e2e-roundup-owner-${stamp}@example.com`
    const gmaEmail = `e2e-roundup-gma-${stamp}@example.com`
    const diaryName = `Emma's diary ${stamp}`
    const title = `Emma's first swim ${stamp}`
    const body = 'We swam at the lake by the old mill.'
    const comment = `So proud ${stamp}`

    // Grandma follows the owner's diary; the owner publishes, Grandma comments.
    const ctx = await playwrightRequest.newContext()
    const owner = await register(ctx, ownerEmail, 'Andrew')
    const gma = await register(ctx, gmaEmail, 'Grandma Jo')
    const ownerId = await userId(ctx, owner)
    const gmaId = await userId(ctx, gma)
    const { id: diaryId } = await post(ctx, '/v1/diaries', owner, { name: diaryName, timezone: 'UTC' })
    const { token: invite } = await post(ctx, `/v1/diaries/${diaryId}/invitations`, owner, { email: gmaEmail, role: 'viewer' })
    await confirmEmail(gmaEmail)
    await post(ctx, `/v1/invitations/${invite}/accept`, gma)
    const { id: entryId } = await post(ctx, `/v1/diaries/${diaryId}/entries`, owner, {
      entry_date: '2026-05-16', title, body_markdown: body,
    })
    await post(ctx, `/v1/entries/${entryId}/publish`, owner)
    await post(ctx, `/v1/entries/${entryId}/comments`, gma, { body: comment })
    await ctx.dispose()

    // Saturday 09:00 comes for both.
    expect(queueRoundup(ownerId)).toBe(true)
    expect(queueRoundup(gmaId)).toBe(true)

    const forOwner = await newestMail(ownerEmail, 'weekly_roundup')
    const forGma = await newestMail(gmaEmail, 'weekly_roundup')
    expect(forOwner.subject).toBe('This week on Perfect Day')
    expect(forOwner.text_body).toContain('Your diary: 1 new comment.')
    expect(forGma.text_body).toContain('From Andrew: 1 new entry.')
    // Counts and the keeper's name only: never the diary, the entry or the comment.
    for (const mail of [forOwner, forGma]) {
      for (const secret of ['Emma', title, body, comment, 'lake']) {
        expect(mail.subject).not.toContain(secret)
        expect(mail.text_body).not.toContain(secret)
      }
    }

    // Grandma's switch is on, the email's link turns it off.
    const unsubscribe = linkIn(forGma, '/unsubscribe')
    expect(unsubscribe).toMatch(/^http:\/\/localhost:3000\/unsubscribe\?u=[0-9a-f-]+&t=[A-Za-z0-9_-]+$/)
    const page = await signIn(browser, gmaEmail)
    await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 15_000 })
    await page.goto('/profile')
    const roundupSwitch = page.getByRole('switch', { name: 'Weekly round-up' })
    await expect(roundupSwitch).toBeChecked({ timeout: 10_000 })

    await page.goto(unsubscribe)
    await expect(page.getByText('Stop the weekly round-up email?')).toBeVisible({ timeout: 10_000 })
    await page.getByRole('button', { name: 'Turn off the weekly round-up' }).click()
    await expect(page.getByText("You won't get the weekly round-up any more. You can turn it back on in Profile.")).toBeVisible({
      timeout: 10_000,
    })

    await page.goto('/profile')
    await expect(roundupSwitch).not.toBeChecked({ timeout: 10_000 })
    await page.context().close()
  })
})

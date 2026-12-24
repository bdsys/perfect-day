/**
 * Email in browser tests (row 127). The test stack sends with the log sender and mounts
 * the dev mailbox (`GET /v1/dev/mailbox?to=`), so a test reads the links a person would
 * get by email. A password account must confirm its email before it can open an invite:
 * `confirmEmail` does what the person would, opening the newest confirm link.
 */

import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { expect, request as playwrightRequest } from '@playwright/test'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'
const REPO_ROOT = path.resolve(__dirname, '../../..')

export type Mail = { kind: string; subject: string; text_body: string | null; created_at: string }

/** The newest mails to *to*, newest first. */
export async function mailbox(to: string): Promise<Mail[]> {
  const ctx = await playwrightRequest.newContext()
  try {
    const r = await ctx.get(`${API}/v1/dev/mailbox`, { params: { to } })
    if (!r.ok()) throw new Error(`Mailbox failed: ${r.status()} ${await r.text()}`)
    return (await r.json()) as Mail[]
  } finally {
    await ctx.dispose()
  }
}

/** The newest mail of *kind* to *to*, waiting for it to be queued. */
export async function newestMail(to: string, kind: string): Promise<Mail> {
  let found: Mail | undefined
  await expect
    .poll(async () => {
      found = (await mailbox(to)).find((m) => m.kind === kind)
      return found !== undefined
    }, { message: `a ${kind} email to ${to}`, timeout: 10_000 })
    .toBe(true)
  return found as Mail
}

/** The first link in *mail*'s text whose path starts with *pathPrefix* (e.g. '/confirm/'). */
export function linkIn(mail: Mail, pathPrefix: string): string {
  const link = (mail.text_body ?? '').match(/https?:\/\/\S+/g)?.find((u) => new URL(u).pathname.startsWith(pathPrefix))
  if (!link) throw new Error(`No ${pathPrefix} link in the ${mail.kind} email`)
  return link
}

/** The newest link to the confirm page sent to *email*. */
export async function confirmLink(email: string): Promise<string> {
  return linkIn(await newestMail(email, 'confirm_email'), '/confirm/')
}

/** Confirm *email*'s account through its newest confirm link, as opening it would. */
export async function confirmEmail(email: string): Promise<void> {
  const token = new URL(await confirmLink(email)).pathname.split('/').pop()
  const ctx = await playwrightRequest.newContext()
  try {
    const r = await ctx.post(`${API}/v1/auth/email/confirm`, { data: { token } })
    if (!r.ok()) throw new Error(`Confirm failed: ${r.status()} ${await r.text()}`)
  } finally {
    await ctx.dispose()
  }
}

/**
 * Queue this week's round-up for one person now, as the Saturday beat task would at their
 * 09:00 (the beat only picks who is due; `queue_roundup` builds and queues it). Returns
 * whether one was queued.
 *
 * The test stack's own beat may have queued one already (Saturday 09:05 UTC is 09:05 in a
 * UTC diary's zone): `roundup_sent_at` is cleared in the same transaction first, so this
 * always queues a fresh one with everything set up so far, and it is the newest in the
 * mailbox. The cleared row stays locked until the commit, so the beat can't slip in.
 */
export function queueRoundup(userId: string): boolean {
  if (!/^[0-9a-f-]{36}$/.test(userId)) throw new Error(`Not a user id: ${userId}`)
  const code = [
    'import asyncio, uuid',
    'from datetime import UTC, datetime',
    'from sqlalchemy import update',
    'from app.models import User',
    'from app.services.email.roundup import queue_roundup',
    'from app.workers.utils import db_session',
    'async def main():',
    `    uid = uuid.UUID("${userId}")`,
    '    async with db_session() as db:',
    '        await db.execute(update(User).where(User.id == uid).values(roundup_sent_at=None))',
    '        print(await queue_roundup(db, uid, datetime.now(tz=UTC)))',
    'asyncio.run(main())',
  ].join('\n')
  const out = execFileSync(
    'docker',
    ['compose', '-f', 'docker-compose.yml', '-f', 'docker-compose.test.yml', 'exec', '-T',
      'api', 'python', '-c', code],
    { cwd: REPO_ROOT, stdio: 'pipe' },
  )
  return out.toString().trim().split('\n').pop() === 'True'
}

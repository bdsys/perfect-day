'use client'

import { useState } from 'react'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'

const DISMISSED = 'confirm-email-reminder-dismissed'

/** 'mom@example.com' becomes 'm•••@example.com' (the server's mask_email). */
export function maskEmail(email: string): string {
  const at = email.indexOf('@')
  const local = at < 0 ? email : email.slice(0, at)
  const domain = at < 0 ? '' : email.slice(at + 1)
  return `${local.slice(0, 1)}•••@${domain}`
}

function wasDismissed(): boolean {
  try {
    return sessionStorage.getItem(DISMISSED) === '1'
  } catch {
    return false
  }
}

/**
 * Row 127: a password account that has not opened its confirm link is asked once per
 * visit. Google accounts and confirmed ones never see it, nor (R23) an account that was
 * never sent a link: those from before row 127 are asked only at an invite or a reset.
 */
export default function ConfirmEmailReminder() {
  const { user } = useAuth()
  const [hidden, setHidden] = useState(wasDismissed)
  const [note, setNote] = useState('')
  const [sending, setSending] = useState(false)

  if (!user || user.email_verified !== false || !user.confirm_pending || hidden) return null

  async function send() {
    setSending(true)
    setNote('')
    try {
      await api.auth.sendConfirmEmail()
      setNote('Sent.')
    } catch {
      setNote("Couldn't send it just now. Try again in a little while.")
    } finally {
      setSending(false)
    }
  }

  function dismiss() {
    try {
      sessionStorage.setItem(DISMISSED, '1')
    } catch {}
    setHidden(true)
  }

  return (
    <div className="card" role="status" style={{ marginBottom: '1rem' }}>
      <p>
        Confirm your email: we sent a link to {maskEmail(user.email)}.{' '}
        <button type="button" className="btn btn-secondary" disabled={sending} onClick={send}>
          Send it again
        </button>{' '}
        <button type="button" className="btn btn-secondary" aria-label="Dismiss" onClick={dismiss}>
          ×
        </button>
      </p>
      {note && <p style={{ fontSize: '0.875rem', color: 'var(--text-muted)' }}>{note}</p>}
    </div>
  )
}

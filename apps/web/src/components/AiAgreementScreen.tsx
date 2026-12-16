'use client'

import Link from 'next/link'
import { useState } from 'react'
import { AgreementText } from '@/components/AiText'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { navigateTo } from '@/lib/navigate'

/**
 * Row 112: shown once, in place of any app page, to an account that has not agreed to the
 * AI: Google sign-ups, and accounts from before the agreement. Nothing of the account's
 * diaries reaches the AI until it agrees (the server refuses too).
 */
export default function AiAgreementScreen() {
  const { refreshUser, logout } = useAuth()
  const [agreed, setAgreed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function handleAgree() {
    setError('')
    setBusy(true)
    try {
      await api.auth.agreeToAi()
      await refreshUser()
    } catch {
      setError("Couldn't save. Please try again.")
      setBusy(false)
    }
  }

  async function handleSignOut() {
    setBusy(true)
    try {
      await logout()
    } finally {
      navigateTo('/login')
    }
  }

  return (
    <div className="container" style={{ maxWidth: 480, paddingTop: '4rem' }}>
      <div className="card">
        <h1 style={{ fontSize: '1.5rem', fontWeight: 700, marginBottom: '1rem' }}>Before you start</h1>
        <label className="ai-agreement">
          <input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} />
          <span>
            <AgreementText />
          </span>
        </label>
        <p style={{ fontSize: '0.85rem', color: 'var(--text-muted)', marginBottom: '1rem' }}>
          Rather not? You can <Link href="/profile">delete your account</Link> or{' '}
          <Link href="/contact">ask us a question</Link> first.
        </p>
        {error && <p role="alert" className="error-message" style={{ marginBottom: '1rem' }}>{error}</p>}
        <div style={{ display: 'flex', gap: '0.75rem' }}>
          <button className="btn btn-primary" onClick={handleAgree} disabled={!agreed || busy}>
            I agree
          </button>
          <button className="btn btn-secondary" onClick={handleSignOut} disabled={busy}>
            Sign out
          </button>
        </div>
      </div>
    </div>
  )
}

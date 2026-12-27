'use client'

import Link from 'next/link'
import { useEffect, useRef, useState } from 'react'
import { AgreementText } from '@/components/AiText'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { navigateTo } from '@/lib/navigate'

interface Props {
  /** What agreeing accepts: the newest change shown here. */
  version: number
  /** A sentence for each change since they last agreed; none if they never did. */
  changes: string[]
  /** They were on a page, which waits behind this one with whatever was typed in it. */
  keptPage?: boolean
}

/**
 * In place of any app page, until the account agrees. Row 112: Google sign-ups and accounts
 * from before the agreement. Row 133: everyone, when something changes that matters to
 * families (apps/api/app/core/agreement.py). The server refuses too.
 */
export default function AiAgreementScreen({ version, changes, keptPage = false }: Props) {
  const { refreshUser, logout } = useAuth()
  const [agreed, setAgreed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const headingRef = useRef<HTMLHeadingElement>(null)

  // It came up over what they were doing: start there, not at the foot of the page.
  useEffect(() => {
    if (keptPage) headingRef.current?.focus()
  }, [keptPage])

  // A link must not take them off the page that waits.
  const tab = keptPage ? { target: '_blank', rel: 'noopener noreferrer' } : {}

  async function handleAgree() {
    setError('')
    setBusy(true)
    try {
      await api.auth.agreeToAi(version)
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
        <h1 ref={headingRef} tabIndex={-1} style={{ fontSize: '1.5rem', fontWeight: 700, marginBottom: '1rem', outline: 'none' }}>
          {changes.length > 0 ? 'Before you go on' : 'Before you start'}
        </h1>
        {changes.length > 0 && (
          <>
            <p style={{ marginBottom: '0.5rem' }}>What’s new since you last agreed:</p>
            <ul style={{ paddingLeft: '1.25rem', marginBottom: '1rem' }}>
              {changes.map((text) => <li key={text}>{text}</li>)}
            </ul>
          </>
        )}
        {keptPage && (
          <p style={{ marginBottom: '1rem' }}>
            Anything you were writing is still here. Once you agree, you’ll be right back where you were.
          </p>
        )}
        <label className="ai-agreement">
          <input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} />
          <span>
            <AgreementText newTab={keptPage} />
          </span>
        </label>
        <p style={{ fontSize: '0.85rem', color: 'var(--text-muted)', marginBottom: '1rem' }}>
          Rather not? You can <Link href="/profile" {...tab}>delete your account</Link> or{' '}
          <Link href="/contact" {...tab}>ask us a question</Link> first.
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

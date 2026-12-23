'use client'

import { Suspense, useEffect, useState } from 'react'
import Link from 'next/link'
import { useRouter, useSearchParams } from 'next/navigation'
import { ApiError } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { AgreementText } from '@/components/AiText'
import GoogleSignInButton from '@/components/GoogleSignInButton'
import { authErrorMessage } from '@/lib/authErrors'
import { HOME, INVITE_PATH, goNext, safeNext } from '@/lib/nextPath'

export default function RegisterPage() {
  return (
    <Suspense>
      <RegisterForm />
    </Suspense>
  )
}

function RegisterForm() {
  const router = useRouter()
  const next = safeNext(useSearchParams().get('next'))
  const nextQuery = next === HOME ? '' : `?next=${encodeURIComponent(next)}`
  const { user, loading: authLoading, register, loginWithGoogle } = useAuth()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [displayName, setDisplayName] = useState('')
  // Row 112: the AI agreement, required to sign up with an email.
  const [agreed, setAgreed] = useState(false)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    if (!authLoading && user) {
      goNext(next, router, true)
    }
  }, [authLoading, user, router, next])

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      // From an invite, the confirm email brings them back to it (row 127).
      await register(email, password, displayName || undefined, INVITE_PATH.test(next) ? next : undefined)
      goNext(next, router)
    } catch (err: unknown) {
      setError(authErrorMessage(err, 'Registration failed'))
    } finally {
      setLoading(false)
    }
  }

  async function handleGoogleCredential(idToken: string) {
    setError('')
    setLoading(true)
    try {
      await loginWithGoogle(idToken)
      goNext(next, router)
    } catch (err: unknown) {
      if (err instanceof ApiError && err.status === 409) {
        setError('An account with this email exists. Sign in with email and password instead.')
      } else if (err instanceof ApiError && err.status === 401) {
        setError('This account is unavailable.')
      } else {
        setError('Google sign-in failed. Please try again.')
      }
    } finally {
      setLoading(false)
    }
  }

  if (authLoading || user) {
    return <div className="loading">Loading…</div>
  }

  return (
    <div className="container" style={{ maxWidth: 400, paddingTop: '4rem' }}>
      <div className="card">
        <h1 style={{ fontSize: '1.5rem', fontWeight: 700, marginBottom: '1.5rem' }}>Create account</h1>
        <form onSubmit={handleSubmit}>
          <div className="form-field">
            <label className="form-label" htmlFor="name">Display name (optional)</label>
            <input
              id="name"
              type="text"
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              autoComplete="name"
            />
          </div>
          <div className="form-field">
            <label className="form-label" htmlFor="email">Email</label>
            <input
              id="email"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
              autoComplete="email"
            />
          </div>
          <div className="form-field">
            <label className="form-label" htmlFor="password">Password</label>
            <input
              id="password"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
              autoComplete="new-password"
              minLength={8}
            />
          </div>
          <label className="ai-agreement">
            <input
              type="checkbox"
              checked={agreed}
              onChange={(e) => setAgreed(e.target.checked)}
              required
            />
            <span>
              <AgreementText newTab />
            </span>
          </label>
          {error && <p className="error-message">{error}</p>}
          <button
            type="submit"
            className="btn btn-primary"
            disabled={loading || !agreed}
            style={{ width: '100%', marginTop: '0.5rem', justifyContent: 'center' }}
          >
            {loading ? 'Creating account…' : 'Create account'}
          </button>
        </form>
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', margin: '1rem 0' }}>
          <div style={{ flex: 1, height: 1, background: 'var(--border)' }} />
          <span style={{ fontSize: '0.75rem', color: 'var(--text-muted)' }}>or</span>
          <div style={{ flex: 1, height: 1, background: 'var(--border)' }} />
        </div>
        <GoogleSignInButton onCredential={handleGoogleCredential} />
        <p style={{ marginTop: '1rem', fontSize: '0.875rem', textAlign: 'center', color: 'var(--text-muted)' }}>
          Already have an account? <Link href={`/login${nextQuery}`}>Sign in</Link>
        </p>
        <p style={{ marginTop: '0.5rem', fontSize: '0.875rem', textAlign: 'center' }}>
          <Link href="/privacy" target="_blank" rel="noopener noreferrer">Privacy policy</Link>
          {' · '}
          <Link href="/terms" target="_blank" rel="noopener noreferrer">Terms of service</Link>
        </p>
      </div>
    </div>
  )
}

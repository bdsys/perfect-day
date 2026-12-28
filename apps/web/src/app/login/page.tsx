'use client'

import { Suspense, useEffect, useState } from 'react'
import Link from 'next/link'
import { useRouter, useSearchParams } from 'next/navigation'
import { ApiError, api } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { BrandLink } from '@/components/BrandLink'
import GoogleSignInButton from '@/components/GoogleSignInButton'
import { authErrorMessage } from '@/lib/authErrors'
import { formatDeadline } from '@/lib/deadline'
import { HOME, goNext, safeNext } from '@/lib/nextPath'

/**
 * After deleting an account, /login?deleted=<iso> says when it will be deleted, and
 * &emailed=1 that a link to undo it is on its way (row 49).
 */
function DeletionNotice() {
  const params = useSearchParams()
  const iso = params.get('deleted')
  if (!iso || Number.isNaN(new Date(iso).getTime())) return null
  return (
    <p className="success-message" role="status" style={{ marginBottom: '1rem' }}>
      {`Your account will be deleted on ${formatDeadline(iso)}. Log in before then to restore it${
        params.get('emailed') === '1' ? ", or use the link we're emailing you" : ''
      }.`}
    </p>
  )
}

/** For two weeks after a backup was restored: a changed password may be the old one again. */
function RestoredNotice() {
  const [restored, setRestored] = useState(false)
  useEffect(() => {
    let gone = false
    api.auth.signInNotice().then(
      (n) => { if (!gone) setRestored(n.recently_restored) },
      () => {}, // Signing in doesn't depend on it.
    )
    return () => { gone = true }
  }, [])
  if (!restored) return null
  return (
    <p role="status" style={{ fontSize: '0.875rem', marginBottom: '1rem' }}>
      If your password doesn&apos;t work, choose Forgot password.
    </p>
  )
}

export default function LoginPage() {
  return (
    <Suspense>
      <LoginForm />
    </Suspense>
  )
}

function LoginForm() {
  const { user, loading: authLoading, login, loginWithGoogle } = useAuth()
  const router = useRouter()
  const next = safeNext(useSearchParams().get('next'))
  const nextQuery = next === HOME ? '' : `?next=${encodeURIComponent(next)}`
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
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
      await login(email, password)
      goNext(next, router)
    } catch (err: unknown) {
      setError(authErrorMessage(err, 'Login failed'))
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
    <div className="container" style={{ maxWidth: 400, paddingTop: '2.5rem' }}>
      <BrandLink />
      <div className="card">
        <h1 style={{ fontSize: '1.5rem', fontWeight: 700, marginBottom: '1.5rem' }}>Sign in</h1>
        <Suspense>
          <DeletionNotice />
        </Suspense>
        <RestoredNotice />
        <form onSubmit={handleSubmit}>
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
              autoComplete="current-password"
            />
          </div>
          <p style={{ fontSize: '0.875rem', marginBottom: '0.5rem' }}>
            <Link href="/forgot">Forgot password?</Link>
          </p>
          {error && <p className="error-message">{error}</p>}
          <button
            type="submit"
            className="btn btn-primary"
            disabled={loading}
            style={{ width: '100%', marginTop: '0.5rem', justifyContent: 'center' }}
          >
            {loading ? 'Signing in…' : 'Sign in'}
          </button>
        </form>
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', margin: '1rem 0' }}>
          <div style={{ flex: 1, height: 1, background: 'var(--border)' }} />
          <span style={{ fontSize: '0.75rem', color: 'var(--text-muted)' }}>or</span>
          <div style={{ flex: 1, height: 1, background: 'var(--border)' }} />
        </div>
        <GoogleSignInButton onCredential={handleGoogleCredential} />
        <p style={{ marginTop: '1rem', fontSize: '0.875rem', textAlign: 'center', color: 'var(--text-muted)' }}>
          No account? <Link href={`/register${nextQuery}`}>Register</Link>
        </p>
        <p style={{ marginTop: '0.5rem', fontSize: '0.875rem', textAlign: 'center' }}>
          <Link href="/privacy">Privacy policy</Link>
          {' · '}
          <Link href="/terms">Terms of service</Link>
        </p>
      </div>
    </div>
  )
}

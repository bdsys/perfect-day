'use client'

import { useState } from 'react'
import Link from 'next/link'
import { BrandLink } from '@/components/BrandLink'
import { api } from '@/lib/api'
import { authErrorMessage } from '@/lib/authErrors'

export default function ForgotPage() {
  const [email, setEmail] = useState('')
  const [sent, setSent] = useState(false)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      await api.auth.forgotPassword(email)
      setSent(true)
    } catch (err: unknown) {
      setError(authErrorMessage(err, 'Something went wrong. Please try again.'))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="container" style={{ maxWidth: 400, paddingTop: '2.5rem' }}>
      <BrandLink />
      <div className="card">
        <h1 style={{ fontSize: '1.5rem', fontWeight: 700, marginBottom: '1.5rem' }}>Forgot password</h1>
        {sent ? (
          <p role="status">If there&apos;s an account for that address, we&apos;ve sent a link. Read the email for details.</p>
        ) : (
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
            {error && <p className="error-message">{error}</p>}
            <button
              type="submit"
              className="btn btn-primary"
              disabled={loading}
              style={{ width: '100%', marginTop: '0.5rem', justifyContent: 'center' }}
            >
              {loading ? 'Sending…' : 'Send the link'}
            </button>
          </form>
        )}
        <p style={{ marginTop: '1rem', fontSize: '0.875rem', textAlign: 'center', color: 'var(--text-muted)' }}>
          <Link href="/login">Back to sign in</Link>
        </p>
      </div>
    </div>
  )
}

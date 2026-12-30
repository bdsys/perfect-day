'use client'

import { useState } from 'react'
import Link from 'next/link'
import { useParams, useRouter } from 'next/navigation'
import { BrandLink } from '@/components/BrandLink'
import { ApiError } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { authErrorMessage } from '@/lib/authErrors'

const USED = 'This link has already been used or has expired.'

export default function ResetPage() {
  const { token } = useParams<{ token: string }>()
  const router = useRouter()
  const { resetPassword } = useAuth()
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [dead, setDead] = useState(false)
  const [loading, setLoading] = useState(false)

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      await resetPassword(token, password)
      router.replace('/')
    } catch (err: unknown) {
      if (err instanceof ApiError && err.code === 'token_invalid') setDead(true)
      else setError(authErrorMessage(err, 'Could not set the password. Please try again.'))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="container" style={{ maxWidth: 400, paddingTop: '2.5rem' }}>
      <BrandLink />
      <div className="card">
        <h1 style={{ fontSize: '1.5rem', fontWeight: 700, marginBottom: '1.5rem' }}>Choose a new password</h1>
        {dead ? (
          <>
            <p className="error-message">{USED}</p>
            <p style={{ marginTop: '1rem' }}>
              <Link href="/forgot">Send a new link</Link>
            </p>
          </>
        ) : (
          <form onSubmit={handleSubmit}>
            <div className="form-field">
              <label className="form-label" htmlFor="password">New password</label>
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
            {error && <p className="error-message">{error}</p>}
            <button
              type="submit"
              className="btn btn-primary"
              disabled={loading}
              style={{ width: '100%', marginTop: '0.5rem', justifyContent: 'center' }}
            >
              {loading ? 'Saving…' : 'Save password'}
            </button>
          </form>
        )}
      </div>
    </div>
  )
}

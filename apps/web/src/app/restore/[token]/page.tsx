'use client'

import { useState } from 'react'
import Link from 'next/link'
import { useParams } from 'next/navigation'
import { BrandLink } from '@/components/BrandLink'
import { ApiError, api } from '@/lib/api'
import { authErrorMessage } from '@/lib/authErrors'

/**
 * The emailed link that undoes an account's deletion (row 49). Opening it changes nothing,
 * because mail scanners open links; the button restores. It signs nobody in.
 */
export default function RestorePage() {
  const { token } = useParams<{ token: string }>()
  const [state, setState] = useState<'ask' | 'busy' | 'done' | 'dead'>('ask')
  const [error, setError] = useState('')

  async function handleRestore() {
    setError('')
    setState('busy')
    try {
      await api.auth.restoreByLink(token)
      setState('done')
    } catch (e: unknown) {
      if (e instanceof ApiError && e.code === 'token_invalid') {
        setState('dead')
        return
      }
      setError(authErrorMessage(e, "Couldn't restore your account. Try again."))
      setState('ask')
    }
  }

  return (
    <div className="container" style={{ maxWidth: 400, paddingTop: '2.5rem' }}>
      <BrandLink />
      <div className="card">
        <h1 style={{ fontSize: '1.5rem', fontWeight: 700, marginBottom: '1rem' }}>Restore your account?</h1>
        {state === 'done' ? (
          <>
            <p className="success-message" role="status">Your account is restored.</p>
            <p style={{ marginTop: '1rem' }}>
              <Link href="/login">Sign in</Link>
            </p>
          </>
        ) : state === 'dead' ? (
          <>
            <p className="error-message" role="alert">This link has already been used or has expired.</p>
            <p style={{ marginTop: '1rem' }}>
              If your account hasn&apos;t been deleted yet, you can restore it when you sign in.
            </p>
            <p style={{ marginTop: '1rem' }}>
              <Link href="/login">Sign in</Link>
            </p>
          </>
        ) : (
          <>
            <p style={{ marginBottom: '1.5rem' }}>
              Your Perfect Day account is set to be deleted. Restore it to keep your account and everything in it.
            </p>
            {error && <p role="alert" className="error-message" style={{ marginBottom: '1rem' }}>{error}</p>}
            <button type="button" className="btn btn-primary" onClick={handleRestore} disabled={state === 'busy'}>
              Restore my account
            </button>
          </>
        )}
      </div>
    </div>
  )
}

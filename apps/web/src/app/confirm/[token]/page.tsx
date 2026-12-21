'use client'

import { Suspense, useEffect, useRef, useState } from 'react'
import Link from 'next/link'
import { useParams, useRouter, useSearchParams } from 'next/navigation'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { HOME, safeNext } from '@/lib/nextPath'

const INVITE_PATH = /^\/invite\/[A-Za-z0-9_-]+$/

/** Only an invite may be returned to; anything else goes home. */
function destination(raw: string | null): string {
  const next = safeNext(raw)
  return INVITE_PATH.test(next) ? next : HOME
}

export default function ConfirmPage() {
  return (
    <Suspense>
      <Confirm />
    </Suspense>
  )
}

function Confirm() {
  const { token } = useParams<{ token: string }>()
  const router = useRouter()
  const { refreshUser } = useAuth()
  const next = destination(useSearchParams().get('next'))
  const [state, setState] = useState<'working' | 'done' | 'failed'>('working')
  // The link is single use: run once, even where effects run twice.
  const started = useRef(false)

  useEffect(() => {
    if (started.current) return
    started.current = true
    api.auth
      .confirmEmail(token)
      .then(async () => {
        setState('done')
        // Signed in here too: the reminder should go away. Signed out: nothing to refresh.
        await refreshUser().catch(() => {})
        if (next !== HOME) router.replace(next)
      })
      .catch(() => setState('failed'))
  }, [token, next, router, refreshUser])

  return (
    <div className="container" style={{ maxWidth: 400, paddingTop: '4rem' }}>
      <div className="card">
        {state === 'working' && <div className="loading">Loading…</div>}
        {state === 'done' && (
          <>
            <p className="success-message">Email confirmed.</p>
            <p style={{ marginTop: '1rem' }}>
              <Link href={next}>Continue</Link>
            </p>
          </>
        )}
        {state === 'failed' && (
          <>
            <p className="error-message">This link has already been used or has expired.</p>
            <p style={{ marginTop: '1rem' }}>
              <Link href="/">Go to Perfect Day</Link>
            </p>
          </>
        )}
      </div>
    </div>
  )
}

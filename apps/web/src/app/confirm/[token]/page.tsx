'use client'

import { Suspense, useEffect, useRef, useState } from 'react'
import Link from 'next/link'
import { useParams, useRouter, useSearchParams } from 'next/navigation'
import { BrandLink } from '@/components/BrandLink'
import { api } from '@/lib/api'
import { useLeft } from '@/lib/use-left'
import { useAuth } from '@/lib/auth-context'
import { HOME, INVITE_PATH, safeNext } from '@/lib/nextPath'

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
  const { user, loading: authLoading, refreshUser } = useAuth()
  const next = destination(useSearchParams().get('next'))
  const [state, setState] = useState<'working' | 'done' | 'failed'>('working')
  // The link is single use: run once, even where effects run twice.
  const started = useRef(false)
  const left = useLeft()
  const [rechecked, setRechecked] = useState(false)
  const recheckStarted = useRef(false)

  useEffect(() => {
    if (started.current) return
    started.current = true
    api.auth
      .confirmEmail(token)
      .then(async () => {
        setState('done')
        // Signed in here too: the reminder should go away. Signed out: nothing to refresh.
        await refreshUser().catch(() => {})
        if (next !== HOME && !left.current) router.replace(next)
      })
      .catch(() => setState('failed'))
  }, [token, next, router, refreshUser, left])

  // A used link, signed in: the link may simply have been opened before (twice, or in
  // another tab). Look at the account again; if it is confirmed, that is a success.
  useEffect(() => {
    if (state !== 'failed' || authLoading || !user || recheckStarted.current) return
    recheckStarted.current = true
    refreshUser()
      .catch(() => {})
      .finally(() => setRechecked(true))
  }, [state, authLoading, user, refreshUser])

  const alreadyConfirmed = state === 'failed' && rechecked && user?.email_verified === true
  const checking = state === 'failed' && !rechecked && (authLoading || !!user)

  useEffect(() => {
    if (alreadyConfirmed && next !== HOME) router.replace(next)
  }, [alreadyConfirmed, next, router])

  const shown = state === 'done' || alreadyConfirmed ? 'done' : checking ? 'working' : state

  return (
    <div className="container" style={{ maxWidth: 400, paddingTop: '2.5rem' }}>
      <BrandLink />
      <div className="card">
        {shown === 'working' && <div className="loading">Loading…</div>}
        {shown === 'done' && (
          <>
            <p className="success-message">Email confirmed.</p>
            <p style={{ marginTop: '1rem' }}>
              <Link href={next}>Continue</Link>
            </p>
          </>
        )}
        {shown === 'failed' && (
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

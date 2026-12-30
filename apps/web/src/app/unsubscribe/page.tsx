'use client'

import { Suspense, useState } from 'react'
import { useSearchParams } from 'next/navigation'
import Link from 'next/link'
import { BrandLink } from '@/components/BrandLink'
import { api } from '@/lib/api'

export default function UnsubscribePage() {
  return (
    <Suspense>
      <Unsubscribe />
    </Suspense>
  )
}

/**
 * Mail link scanners open links, so nothing is sent until the button is pressed.
 */
function Unsubscribe() {
  const params = useSearchParams()
  const u = params.get('u') ?? ''
  const t = params.get('t') ?? ''
  const [state, setState] = useState<'ask' | 'working' | 'done' | 'failed'>('ask')

  async function confirm() {
    setState('working')
    try {
      await api.auth.unsubscribeRoundup(u, t)
      setState('done')
    } catch {
      setState('failed')
    }
  }

  return (
    <div className="container" style={{ maxWidth: 400, paddingTop: '2.5rem' }}>
      <BrandLink />
      <div className="card">
        {state === 'done' ? (
          <p role="status">You won&apos;t get the weekly round-up any more. You can turn it back on in Profile.</p>
        ) : (
          <>
            <p>Stop the weekly round-up email?</p>
            {state === 'failed' && (
              <p className="error-message" style={{ marginTop: '0.75rem' }}>
                This link doesn&apos;t work. You can turn the weekly round-up off in <Link href="/profile">Profile</Link>.
              </p>
            )}
            <button
              type="button"
              className="btn btn-primary"
              disabled={state === 'working'}
              onClick={confirm}
              style={{ marginTop: '1rem' }}
            >
              {state === 'working' ? 'Turning off…' : 'Turn off the weekly round-up'}
            </button>
          </>
        )}
      </div>
    </div>
  )
}

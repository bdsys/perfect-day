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

const WORDS = {
  roundup: {
    ask: 'Stop the weekly round-up email?',
    button: 'Turn off the weekly round-up',
    done: "You won't get the weekly round-up any more. You can turn it back on in Profile.",
    failed: 'You can turn the weekly round-up off in',
  },
  share: {
    ask: 'Stop the emails before an entry shares itself?',
    button: 'Turn off these emails',
    done: "You won't get an email before an entry shares itself any more. You can turn it back on in Profile.",
    failed: 'You can turn these emails off in',
  },
}

/**
 * Mail link scanners open links, so nothing is sent until the button is pressed.
 */
function Unsubscribe() {
  const params = useSearchParams()
  const u = params.get('u') ?? ''
  const t = params.get('t') ?? ''
  const kind = params.get('k') === 'share' ? 'share' : undefined // row 169
  const words = WORDS[kind ?? 'roundup']
  const [state, setState] = useState<'ask' | 'working' | 'done' | 'failed'>('ask')

  async function confirm() {
    setState('working')
    try {
      await api.auth.unsubscribeRoundup(u, t, kind)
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
          <p role="status">{words.done}</p>
        ) : (
          <>
            <p>{words.ask}</p>
            {state === 'failed' && (
              <p className="error-message" style={{ marginTop: '0.75rem' }}>
                This link doesn&apos;t work. {words.failed} <Link href="/profile">Profile</Link>.
              </p>
            )}
            <button
              type="button"
              className="btn btn-primary"
              disabled={state === 'working'}
              onClick={confirm}
              style={{ marginTop: '1rem' }}
            >
              {state === 'working' ? 'Turning off…' : words.button}
            </button>
          </>
        )}
      </div>
    </div>
  )
}

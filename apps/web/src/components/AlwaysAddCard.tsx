'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { api, ApiError } from '@/lib/api'

/**
 * Asked after a manual pick: "Always add ...?" One tap makes a rule for the event's
 * title. "No" saves nothing. The server decides whether there is anything to ask.
 */
export function AlwaysAddCard({ entryId, diaryId }: { entryId: string; diaryId: string }) {
  const [title, setTitle] = useState<string | null>(null)
  const [state, setState] = useState<'asking' | 'sending' | 'failed' | 'added'>('asking')

  useEffect(() => {
    let gone = false
    api.rules.getAlways(entryId)
      .then((r) => { if (!gone) setTitle(r.title) })
      .catch(() => {}) // a bonus question: the entry page works without it
    return () => { gone = true }
  }, [entryId])

  async function yes(shown: string) {
    setState('sending')
    try {
      await api.rules.makeAlways(entryId, shown)
      setState('added')
    } catch (e: unknown) {
      if (!(e instanceof ApiError && e.status === 409)) {
        setState('failed')
        return
      }
      // Renamed, or covered by a rule by now: ask again about what is there.
      const now = await api.rules.getAlways(entryId).catch(() => ({ title: null }))
      setTitle(now.title)
      setState('asking')
    }
  }

  if (title === null) return null

  return (
    <div className="card" style={{ marginTop: '1rem' }}>
      {state === 'added' ? (
        <p role="status" style={{ margin: 0 }}>
          Added. You can change it on the <Link href={`/diaries/${diaryId}/rules`}>rules page</Link>
        </p>
      ) : (
        <>
          <p style={{ margin: '0 0 0.75rem', overflowWrap: 'anywhere' }}>{`Always add "${title}"?`}</p>
          <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
            <button className="btn btn-primary" disabled={state === 'sending'} onClick={() => yes(title)}>
              Yes, always
            </button>
            <button className="btn btn-secondary" disabled={state === 'sending'} onClick={() => setTitle(null)}>
              No
            </button>
          </div>
          {state === 'failed' && (
            <p role="alert" className="error-message" style={{ margin: '0.75rem 0 0' }}>
              {"Couldn't add it. Try again."}
            </p>
          )}
        </>
      )}
    </div>
  )
}

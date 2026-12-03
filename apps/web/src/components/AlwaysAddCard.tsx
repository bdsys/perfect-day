'use client'

import { useEffect, useId, useRef, useState } from 'react'
import Link from 'next/link'
import { api, ApiError } from '@/lib/api'

/**
 * Asked after a manual pick: "Always add ...?" One tap makes a rule for the event's
 * title. "No" saves nothing. The server decides whether there is anything to ask.
 */
export function AlwaysAddCard({
  entryId,
  diaryId,
  aiDraftsLimit,
}: {
  entryId: string
  diaryId: string
  /** The owner's AI drafts a month; null: no limit. */
  aiDraftsLimit: number | null
}) {
  const [title, setTitle] = useState<string | null>(null)
  const [state, setState] = useState<'asking' | 'sending' | 'failed' | 'added'>('asking')
  const questionId = useId()
  const noteId = useId()
  const answerRef = useRef<HTMLParagraphElement>(null)

  // The buttons are gone by now, so the keyboard would otherwise lose its place.
  useEffect(() => {
    if (state === 'added') answerRef.current?.focus()
  }, [state])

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
      const status = e instanceof ApiError ? e.status : null
      if (status === 403 || status === 404) {
        setTitle(null) // read-only by now, or the entry is gone: trying again can't help
        return
      }
      if (status !== 409) {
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
      {state !== 'added' && (
        <div role="group" aria-labelledby={questionId}>
          <p id={questionId} style={{ margin: '0 0 0.75rem', overflowWrap: 'anywhere' }}>{`Always add "${title}"?`}</p>
          {aiDraftsLimit !== null && (
            <p id={noteId} style={{ margin: '-0.5rem 0 0.75rem', fontSize: '0.85rem', color: 'var(--text-muted)' }}>
              {`Each new entry uses 1 of your ${aiDraftsLimit} AI drafts a month.`}
            </p>
          )}
          <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
            <button className="btn btn-primary" aria-describedby={aiDraftsLimit !== null ? noteId : undefined} disabled={state === 'sending'} onClick={() => yes(title)}>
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
        </div>
      )}
      {/* Always here, so a screen reader reads its text when it appears. */}
      <p ref={answerRef} role="status" tabIndex={-1} style={{ margin: 0, outline: 'none' }}>
        {state === 'added' && (
          <>Added. You can change it on the <Link href={`/diaries/${diaryId}/rules`}>rules page</Link></>
        )}
      </p>
    </div>
  )
}

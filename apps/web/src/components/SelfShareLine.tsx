'use client'

import { type Entry, type SelfShare } from '@/lib/api'
import { sharesItself, waitingText, whenShared, withPeople } from '@/lib/selfShare'
import { useNow } from '@/lib/useNow'
import { useKeepAsDraft } from './useKeepAsDraft'

interface Props {
  entry: Pick<Entry, 'id' | 'self_share'>
  onKept: (now: SelfShare) => void
  /** It went out a moment before (*late*), or is gone: show it as it is now. Keep this line on
   * the page then, or say it yourself: it tells them they were too late. */
  onGone: (late: boolean) => void
  /** Only where the page has no Publish button of its own. */
  onShareNow?: () => void
}

/** On a draft of an automatic rule: when it shares itself and how to stop it, or why it waits. */
export function SelfShareLine({ entry, onKept, onGone, onShareNow }: Props) {
  const { busy, error, keep } = useKeepAsDraft(entry.id, { onKept, onGone })
  const now = useNow()
  const s = entry.self_share
  const waits = waitingText(s)
  return (
    <>
      {waits && <p className="self-share-waits">{waits}</p>}
      {sharesItself(s) && (
        <div className="self-share">
          <strong>{`Shares itself ${withPeople(s.people)} ${whenShared(s.shares_at, now)}`}</strong>
          <span className="self-share-buttons">
            {onShareNow && (
              <button type="button" className="btn btn-primary" disabled={busy} onClick={onShareNow}>Share now</button>
            )}
            <button type="button" className="btn btn-secondary" disabled={busy} onClick={keep}>Keep as draft</button>
          </span>
        </div>
      )}
      {error && <p className="error-message" role="alert">{error}</p>}
    </>
  )
}

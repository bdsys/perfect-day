'use client'

import { useCallback, useEffect, useState } from 'react'
import Link from 'next/link'
import { api, type RunningShare } from '@/lib/api'
import { onSelfShareChange, whenShared, withPeople } from '@/lib/selfShare'
import { useOnReturn } from '@/lib/useOnReturn'
import { usePolling } from '@/lib/usePolling'
import { useKeepAsDraft } from './useKeepAsDraft'

const LOOK_AGAIN_MS = 60_000
const AT_FIRST = 3

function Row({ share, inOneDiary, onDone }: { share: RunningShare; inOneDiary: boolean; onDone: () => void }) {
  const { busy, error, keep } = useKeepAsDraft(share.entry_id, { onKept: onDone, onGone: onDone })
  const title = share.title?.trim()
  const what = !title ? `An entry in ${share.diary_name}` : inOneDiary ? `'${title}'` : `'${title}' in ${share.diary_name}`
  return (
    <li>
      <span>
        {`${what} will be shared ${withPeople(share.people)} `}
        <strong>{whenShared(share.shares_at, new Date())}</strong>.
      </span>
      <span className="self-share-buttons">
        <Link href={`/entries/${share.entry_id}`} className="btn btn-primary">Read it</Link>
        <button type="button" className="btn btn-secondary" disabled={busy} onClick={keep}>Keep as draft</button>
      </span>
      {error && <p className="error-message" role="alert">{error}</p>}
    </li>
  )
}

/**
 * At the top of a page for as long as an entry is about to share itself (row 169). There is no
 * notice on the phone yet, so this must be impossible to miss (Andrew, 2027-01-01). Viewers
 * get an empty answer, and no banner.
 */
export function SharingSoon({ diaryId }: { diaryId?: string }) {
  const [shares, setShares] = useState<RunningShare[]>([])
  const [all, setAll] = useState(false)

  const look = useCallback(async () => {
    try {
      setShares((await api.selfShares.list()).entries)
    } catch {
      // What is on screen stays; it looks again in a minute.
    }
  }, [])
  usePolling(look, LOOK_AGAIN_MS, true)
  useOnReturn(() => void look())
  useEffect(() => onSelfShareChange(() => void look()), [look])

  const here = diaryId ? shares.filter((s) => s.diary_id === diaryId) : shares
  if (here.length === 0) return null
  const shown = all ? here : here.slice(0, AT_FIRST)
  return (
    <section className="sharing-soon" aria-label="About to be shared">
      <ul>
        {shown.map((s) => <Row key={s.entry_id} share={s} inOneDiary={!!diaryId} onDone={() => void look()} />)}
      </ul>
      {here.length > shown.length && (
        <button type="button" className="btn btn-secondary" onClick={() => setAll(true)}>
          {`Show ${here.length - shown.length} more`}
        </button>
      )}
    </section>
  )
}

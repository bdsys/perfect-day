'use client'

import { useState } from 'react'
import { api, ApiError, type SelfShare } from '@/lib/api'
import { selfShareChanged, TOO_LATE } from '@/lib/selfShare'

interface Answers {
  onKept: (now: SelfShare) => void
  /** It isn't a draft any more, or isn't there. *late*: it went out just before the press. What
   * shows `error` may be gone with the draft, so whoever is left must say so. */
  onGone: (late: boolean) => void
}

/** "Keep as draft" on an entry that is about to share itself (row 169). */
export function useKeepAsDraft(entryId: string, { onKept, onGone }: Answers) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function keep() {
    setBusy(true)
    setError('')
    try {
      onKept(await api.entries.keepAsDraft(entryId))
      selfShareChanged(entryId)
    } catch (e: unknown) {
      const late = e instanceof ApiError && e.code === 'already_shared'
      if (late) setError(TOO_LATE)
      else if (!(e instanceof ApiError && e.status === 404)) {
        setError('It is still going to be shared. Try again.')
        return
      }
      onGone(late)
    } finally {
      setBusy(false)
    }
  }

  return { busy, error, keep }
}

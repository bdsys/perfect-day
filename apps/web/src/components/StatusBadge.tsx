'use client'

import type { Entry } from '@/lib/api'
import { STATUS_LABELS } from '@/lib/entryAudience'
import { sharesItself, whenShared } from '@/lib/selfShare'
import { useNow } from '@/lib/useNow'

/** What an entry is, for those who can edit the diary. One that shares itself is never just "draft". */
export function StatusBadge({ entry }: { entry: Pick<Entry, 'status' | 'self_share'> }) {
  const now = useNow()
  if (entry.status === 'draft' && sharesItself(entry.self_share)) {
    return <span className="status-badge status-sharing">{`Shares itself ${whenShared(entry.self_share.shares_at, now)}`}</span>
  }
  return <span className={`status-badge status-${entry.status}`}>{STATUS_LABELS[entry.status]}</span>
}

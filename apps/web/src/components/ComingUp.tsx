'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { api } from '@/lib/api'
import { formatListDate } from '@/lib/date'

interface Row {
  key: string
  date: string
  href: string
  text: string
}

/** Published invitations and wish lists whose date is close, soonest first. Renders nothing when there are none. */
export default function ComingUp({ diaryId }: { diaryId: string }) {
  const [lists, setLists] = useState<Row[]>([])

  useEffect(() => {
    let live = true
    api.wishLists
      .comingUp(diaryId)
      .then((r) => {
        if (!live) return
        const parties: Row[] = (r.parties ?? []).map((p) => ({
          key: `party-${p.id}`,
          date: p.party_date,
          href: `/diaries/${diaryId}/invitations/${p.id}`,
          text: `Invitation · ${p.title} · ${formatListDate(p.party_date)}${p.cancelled ? ' · Cancelled' : ''}`,
        }))
        const wishLists: Row[] = r.wish_lists.map((l) => ({
          key: `list-${l.id}`,
          date: l.list_date,
          href: `/diaries/${diaryId}/wish-lists/${l.id}`,
          text: `Wish list · ${l.title} · ${formatListDate(l.list_date)}`,
        }))
        setLists([...parties, ...wishLists].sort((a, b) => a.date.localeCompare(b.date)))
      })
      .catch(() => {
        // A side box: the diary works without it.
      })
    return () => {
      live = false
    }
  }, [diaryId])

  if (lists.length === 0) return null
  return (
    <section aria-label="Coming up" style={{ marginBottom: '1rem' }}>
      <h2>Coming up</h2>
      <ul style={{ listStyle: 'none', padding: 0, margin: 0 }}>
        {lists.map((l) => (
          <li key={l.key}>
            <Link href={l.href}>{l.text}</Link>
          </li>
        ))}
      </ul>
    </section>
  )
}

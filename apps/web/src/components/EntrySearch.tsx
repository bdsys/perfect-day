'use client'

import { useEffect, useRef, useState, type ReactNode } from 'react'
import Link from 'next/link'
import { api, type EntrySearchResult } from '@/lib/api'
import { formatDateRange } from '@/lib/date'
import { STATUS_LABELS } from '@/lib/entryAudience'
import { foundParts } from '@/lib/foundWords'
import { useOnReturn } from '@/lib/useOnReturn'

const MIN_CHARS = 2
const MAX_CHARS = 200 // the API refuses more
const DEBOUNCE_MS = 300

// The search a result was opened from, so coming back to the diary shows it again. What
// someone looks for is private: it is kept in this tab's memory only, never in the address
// (which is logged) or the browser's storage, and is gone on a reload or sign-out.
let remembered: { diaryId: string; query: string } | null = null

export function rememberedSearch(diaryId: string): string {
  return remembered?.diaryId === diaryId ? remembered.query : ''
}

export function forgetSearch(): void {
  remembered = null
}

function Marked({ text, words }: { text: string; words: string }) {
  return foundParts(text, words).map((p, i) => (p.found ? <mark key={i} className="found-word">{p.text}</mark> : p.text))
}

interface Props {
  diaryId: string
  query: string
  onQuery: (query: string) => void
  /** The diary's usual list, shown while nothing is searched for */
  children: ReactNode
}

/** The search box of a diary (backlog P-5). The server decides what this person may find. */
export function EntrySearch({ diaryId, query, onQuery, children }: Props) {
  const words = query.trim()
  const searching = words.length >= MIN_CHARS
  // What was last answered, and for which words; anything else on screen would be stale.
  const [answer, setAnswer] = useState<{ words: string; result: EntrySearchResult | null } | null>(null)
  const box = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (!searching) return
    let stale = false
    const timer = setTimeout(() => {
      api.entries.search(diaryId, words)
        .then((result) => { if (!stale) setAnswer({ words, result }) })
        .catch(() => { if (!stale) setAnswer({ words, result: null }) })
    }, DEBOUNCE_MS)
    return () => {
      stale = true
      clearTimeout(timer)
    }
  }, [diaryId, words, searching])

  // Back on this page: a result may be gone, or not for this person any more.
  useOnReturn(() => {
    if (!searching) return
    api.entries.search(diaryId, words).then(
      (result) => setAnswer((cur) => (cur?.words === words ? { words, result } : cur)),
      () => {},
    )
  })

  const current = answer?.words === words ? answer : null
  // While the next answer is on its way, the last results stay, so the page doesn't jump.
  const result = answer?.result
  const foundBy = answer?.words ?? ''

  return (
    <>
      {/* On a phone, Enter puts the keyboard away; the results are already there. */}
      <form role="search" onSubmit={(e) => { e.preventDefault(); box.current?.blur() }} style={{ marginBottom: '1rem' }}>
        <input
          ref={box}
          type="search"
          className="entry-search"
          aria-label="Search this diary"
          placeholder="Search this diary"
          autoComplete="off"
          enterKeyHint="search"
          maxLength={MAX_CHARS}
          value={query}
          onChange={(e) => onQuery(e.target.value)}
        />
      </form>
      {!searching ? children : (
        <>
          {current && !current.result ? (
            <p className="error-message" role="alert">Search isn&apos;t working right now. Try again in a minute.</p>
          ) : (
            <p role="status" className="month-note" style={{ marginBottom: '0.75rem' }}>
              {!current?.result ? 'Searching…'
                : current.result.more ? `The newest ${current.result.entries.length} are shown. Add another word to narrow it down.`
                : current.result.entries.length === 0 ? 'No entries found'
                : `${current.result.entries.length} ${current.result.entries.length === 1 ? 'entry' : 'entries'} found`}
            </p>
          )}
          {result?.entries.map((e) => (
            <Link
              key={e.id}
              href={`/entries/${e.id}`}
              onClick={() => { remembered = { diaryId, query } }}
              style={{ display: 'block', textDecoration: 'none', color: 'inherit' }}
            >
              <div className={`entry-card ${e.status}`}>
                <div className="entry-date">{formatDateRange(e.entry_date, e.entry_end_date)}</div>
                <div className="entry-title">{e.title ? <Marked text={e.title} words={foundBy} /> : '(no title yet)'}</div>
                {e.snippet && <div className="entry-preview" style={{ overflowWrap: 'anywhere' }}><Marked text={e.snippet} words={foundBy} /></div>}
                {e.status === 'draft' && <span className="status-badge status-draft">draft</span>}
                {e.status === 'just_us' && <span className="status-badge status-just_us">{STATUS_LABELS.just_us}</span>}
              </div>
            </Link>
          ))}
        </>
      )}
    </>
  )
}

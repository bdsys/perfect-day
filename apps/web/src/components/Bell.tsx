'use client'

import { useCallback, useEffect, useRef, useState, type MouseEvent } from 'react'
import Link from 'next/link'
import { api, type Notice } from '@/lib/api'
import { useFeedSummary } from '@/lib/feed-summary'
import { openAt } from '@/lib/navigate'
import { noticeText, timeAgo } from '@/lib/talk'

/**
 * Row 122: what others said on your entries, and after your own comments. The count comes
 * with the header's summary; the list is asked for each time it is opened.
 */
export function Bell() {
  const { summary, pathname, refresh } = useFeedSummary()
  const fresh = summary?.new_notices ?? 0
  const [open, setOpen] = useState(false)
  const [notices, setNotices] = useState<Notice[] | null>(null)
  const [failed, setFailed] = useState(false)
  const wrapRef = useRef<HTMLDivElement>(null)
  const buttonRef = useRef<HTMLButtonElement>(null)

  const load = useCallback(async () => {
    setFailed(false)
    setNotices(null)
    let asOf: string
    try {
      const bell = await api.bell.list()
      setNotices(bell.notices)
      asOf = bell.as_of
    } catch {
      setFailed(true)
      return
    }
    // If this fails only the count stays up; the next look clears it.
    await api.bell.seen(asOf).then(refresh).catch(() => undefined)
  }, [refresh])

  useEffect(() => {
    if (!open) return
    function onKey(e: KeyboardEvent) {
      if (e.key !== 'Escape') return
      setOpen(false)
      buttonRef.current?.focus()
    }
    function onOutside(e: Event) {
      if (!wrapRef.current?.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('keydown', onKey)
    document.addEventListener('mousedown', onOutside)
    document.addEventListener('focusin', onOutside)
    return () => {
      document.removeEventListener('keydown', onKey)
      document.removeEventListener('mousedown', onOutside)
      document.removeEventListener('focusin', onOutside)
    }
  }, [open])

  function toggle() {
    if (!open) void load()
    setOpen(!open)
  }

  function follow(e: MouseEvent, notice: Notice, href: string) {
    if (e.ctrlKey || e.metaKey || e.shiftKey) return
    setOpen(false)
    if (pathname !== `/entries/${notice.entry_id}`) return
    // Already on that entry: a link to where you are would not bring in the new comment.
    e.preventDefault()
    openAt(href)
  }

  return (
    <div className="bell" ref={wrapRef}>
      <button
        ref={buttonRef}
        type="button"
        className="bell-btn"
        aria-label={fresh > 0 ? `Notices, ${fresh} new` : 'Notices'}
        aria-expanded={open}
        onClick={toggle}
      >
        <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M6 9a6 6 0 0 1 12 0c0 6 2.5 7.5 2.5 7.5h-17S6 15 6 9Z" />
          <path d="M10 20a2.2 2.2 0 0 0 4 0" />
        </svg>
        {fresh > 0 && <span className="count-badge">{fresh > 9 ? '9+' : fresh}</span>}
      </button>
      {open && (
        <div className="bell-list" role="region" aria-label="Notices">
          {failed ? (
            <p className="error-message" role="alert">
              Notices could not be loaded.{' '}
              <button type="button" className="talk-link" onClick={load}>Try again</button>
            </p>
          ) : !notices ? (
            <p className="bell-empty">Loading…</p>
          ) : notices.length === 0 ? (
            <p className="bell-empty">Nothing new yet. Comments and reactions will show up here.</p>
          ) : (
            <ul>
              {notices.map((n) => {
                const href = `/entries/${n.entry_id}#comments`
                return (
                  <li key={`${n.kind} ${n.entry_id} ${n.at}`}>
                    <Link href={href} onClick={(e) => follow(e, n, href)}>
                      <span className="bell-line">
                        {noticeText(n)}
                        <small>{`${n.diary_name} · ${timeAgo(n.at, new Date())}`}</small>
                      </span>
                      {n.is_new && <span className="new-tag">New</span>}
                    </Link>
                  </li>
                )
              })}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}

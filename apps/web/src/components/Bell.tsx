'use client'

import { useCallback, useEffect, useRef, useState, type MouseEvent } from 'react'
import Link from 'next/link'
import { api, type Notice } from '@/lib/api'
import { useFeedSummary } from '@/lib/feed-summary'
import { noticeHref, noticeText, showComments, showDrafts, showEntry, showPhotoInbox, timeAgo } from '@/lib/talk'

function Line({ n }: { n: Notice }) {
  return (
    <>
      <span className="bell-line">
        {noticeText(n)}
        <small>
          {/* A line about new drafts, or a diary shared with you, has already named the diary; one about a special day may be for several. */}
          {`${n.kind === 'drafts' || n.kind === 'diary_shared' || !n.diary_name ? '' : `${n.diary_name} · `}${timeAgo(n.at, new Date())}`}
        </small>
      </span>
      {n.is_new && <span className="new-tag">New</span>}
    </>
  )
}

/**
 * Row 122: what others said on your entries, and after your own comments. Row 128: drafts
 * new to you, a line per diary. Row 140: a special day without an entry, a line per day. The
 * count comes with the header's summary; the list is asked for each time it is opened.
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

  function follow(e: MouseEvent, notice: Notice) {
    if (e.ctrlKey || e.metaKey || e.shiftKey) return
    setOpen(false)
    // Already on that page: what the notice is about loads again in place. Never a page
    // load, which would throw away an edit or a comment being written.
    if (notice.entry_id !== null) {
      if (pathname !== `/entries/${notice.entry_id}`) return
      e.preventDefault()
      // A tag, or photos sent or deleted, is about the entry, not its comments.
      if (['tagged', 'tagged_friend', 'photos_sent', 'photos_deleted', 'self_share', 'self_shared'].includes(notice.kind)) showEntry(notice.entry_id)
      else showComments(notice.entry_id, notice.comment_id)
    } else if (notice.kind === 'drafts' && pathname === noticeHref(notice)) {
      e.preventDefault()
      showDrafts(notice.diary_id!)
    } else if (notice.kind === 'photos' && pathname === '/photo-inbox') {
      showPhotoInbox() // the link still goes: it may be open for one diary only
    }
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
              {notices.map((n) => (
                <li key={`${n.kind} ${n.special_day?.name} ${n.entry_id ?? n.diary_id} ${n.at} ${n.names.join()}`}>
                  {n.page_path ? (
                    // A page of its own, loaded as one: moving there inside the app would tell
                    // the browser's measurements its secret address (row 147).
                    <a href={n.page_path}><Line n={n} /></a>
                  ) : (
                    <Link href={noticeHref(n)} onClick={(e) => follow(e, n)}><Line n={n} /></Link>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}

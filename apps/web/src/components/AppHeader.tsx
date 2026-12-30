'use client'

import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from 'react'
import Link from 'next/link'
import Avatar from '@/components/Avatar'
import { Bell } from '@/components/Bell'
import RestoredNotice from '@/components/RestoredNotice'
import { Rainbow } from '@/home/Rainbow'
import { useAuth } from '@/lib/auth-context'
import { useFeedSummary } from '@/lib/feed-summary'
import { navigateTo } from '@/lib/navigate'

interface Props {
  back?: { href: string; label: string }
}

/** Pages under a diary count as Diaries. */
const DIARY_PAGES = /^\/(diaries|entries|rules)(\/|$)/

/**
 * The one header on every signed-in page: brand, Feed with its unseen count, Diaries,
 * the bell and the account menu, with the number of photos waiting in the photo inbox
 * (row 126). A page's back link sits on its own line below: a phone has no room for both
 * (row 121).
 */
export default function AppHeader({ back }: Props) {
  const { user, avatarUrl, logout } = useAuth()
  const { summary, pathname } = useFeedSummary()
  const fresh = summary?.new_entries ?? 0
  const waiting = summary?.waiting_photos ?? 0
  const waitingLabel = `${waiting} photo${waiting === 1 ? '' : 's'} waiting`
  const [open, setOpen] = useState(false)
  const wrapRef = useRef<HTMLDivElement>(null)
  const buttonRef = useRef<HTMLButtonElement>(null)
  const profileRef = useRef<HTMLAnchorElement>(null)
  const inboxRef = useRef<HTMLAnchorElement>(null)
  const signOutRef = useRef<HTMLButtonElement>(null)

  const close = useCallback(() => {
    setOpen(false)
    buttonRef.current?.focus()
  }, [])

  useEffect(() => {
    if (!open) return
    profileRef.current?.focus()
    function onKey(e: globalThis.KeyboardEvent) {
      if (e.key === 'Escape') close()
    }
    function onDown(e: MouseEvent) {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('keydown', onKey)
    document.addEventListener('mousedown', onDown)
    return () => {
      document.removeEventListener('keydown', onKey)
      document.removeEventListener('mousedown', onDown)
    }
  }, [open, close])

  function onMenuKey(e: KeyboardEvent) {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return
    e.preventDefault()
    const items = [profileRef.current, inboxRef.current, signOutRef.current]
    const at = items.indexOf(document.activeElement as HTMLAnchorElement | HTMLButtonElement | null)
    const step = e.key === 'ArrowDown' ? 1 : -1
    items[(Math.max(at, 0) + step + items.length) % items.length]?.focus()
  }

  async function onSignOut() {
    setOpen(false)
    await logout()
    navigateTo('/login')
  }

  return (
    <>
    <nav className="app-header">
      <div className="app-header-inner">
        <div className="app-header-left">
          <Link href="/" className="app-header-brand">
            <Rainbow size={26} />
            <span className="app-header-name">Perfect Day</span>
          </Link>
        </div>
        {user && (
          <div className="app-header-links">
            <Link
              href="/feed"
              className="app-header-link"
              aria-label={fresh > 0 ? `Feed, ${fresh} new` : undefined}
              aria-current={pathname === '/feed' ? 'page' : undefined}
              onClick={(e) => {
                // Already there, a link does nothing: load it afresh, from the top.
                if (pathname !== '/feed' || e.ctrlKey || e.metaKey || e.shiftKey) return
                e.preventDefault()
                navigateTo('/feed')
              }}
            >
              Feed{fresh > 0 && <span className="count-badge">{fresh > 9 ? '9+' : fresh}</span>}
            </Link>
            <Link
              href="/diaries"
              className="app-header-link"
              aria-current={pathname && DIARY_PAGES.test(pathname) ? 'page' : undefined}
            >
              Diaries
            </Link>
          </div>
        )}
        {user && <Bell />}
        {user && (
          <div className="app-header-account" ref={wrapRef}>
            <button
              ref={buttonRef}
              type="button"
              className="avatar-btn"
              aria-haspopup="menu"
              aria-expanded={open}
              aria-label={waiting > 0 ? `Account menu, ${waitingLabel}` : 'Account menu'}
              onClick={() => setOpen((o) => !o)}
            >
              <Avatar avatar={user.avatar} email={user.email} photoUrl={avatarUrl ?? null} size={34} />
              {waiting > 0 && <span className="count-badge">{waiting > 9 ? '9+' : waiting}</span>}
            </button>
            {open && (
              <div className="app-menu" role="menu" onKeyDown={onMenuKey}>
                <Link ref={profileRef} href="/profile" role="menuitem" className="app-menu-item" onClick={() => setOpen(false)}>
                  Profile
                </Link>
                <Link
                  ref={inboxRef}
                  href="/photo-inbox"
                  role="menuitem"
                  className="app-menu-item"
                  aria-label={waiting > 0 ? `Photo inbox, ${waitingLabel}` : undefined}
                  onClick={() => setOpen(false)}
                >
                  Photo inbox{waiting > 0 && <>{' '}<span className="count-badge">{waiting > 9 ? '9+' : waiting}</span></>}
                </Link>
                <button ref={signOutRef} type="button" role="menuitem" className="app-menu-item" onClick={onSignOut}>
                  Sign out
                </button>
              </div>
            )}
          </div>
        )}
      </div>
    </nav>
    {back && (
      <div className="app-header-backrow">
        <Link href={back.href} className="app-header-back">{back.label}</Link>
      </div>
    )}
    <RestoredNotice night={user?.restored_from} />
    </>
  )
}

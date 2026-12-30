'use client'

import { useCallback, useEffect, useState } from 'react'
import { api, ApiError, type Friend, type PhotoShare } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { limitMessage } from '@/lib/plan'
import DisplayNameForm from './DisplayNameForm'
import { onShowEntry } from '@/lib/talk'
import { PhotoThumbnail } from './PhotoThumbnail'
import { useNamedFriends } from './SendToFriends'

/** At most this many photos in one link (the API refuses more). */
export const MAX_SEND = 20

interface Props {
  entryId: string
  /** The entry's photos, in order. */
  photoIds: string[]
  /** The diary is read-only on its plan: no new links. */
  readOnly: boolean
  plan: { plan_name: string; resets_on: string } | null
  /** Photos were sent, or a link was turned off. */
  onChanged?: () => void
}

function dayMonth(iso: string): string {
  return new Date(iso).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })
}

export function shareStatus(s: PhotoShare): string {
  switch (s.state) {
    case 'opened':
      if (!s.opened_at) return 'Opened'
      return s.opened_by_name
        ? `Opened by ${s.opened_by_name} on ${dayMonth(s.opened_at)}`
        : `Opened on ${dayMonth(s.opened_at)}`
    case 'sent':
      return `Sent to ${s.opened_by_name ?? 'a friend'} on ${dayMonth(s.opened_at!)}`
    case 'off':
      return 'Turned off'
    case 'expired':
      return 'Expired'
    default:
      return 'Not opened yet'
  }
}

function linkFor(token: string): string {
  return `${window.location.origin}/s/${token}`
}

function friendProblem(e: unknown, to: Friend | 'link'): string | null {
  if (to === 'link' || !(e instanceof ApiError)) return null
  if (e.code === 'friend_box_full') return `${to.name} has no room for these photos right now. Nothing was sent.`
  if (e.code === 'not_a_friend') return `You and ${to.name} aren’t friends any more.`
  if (e.code === 'friend_has_no_name') return 'They haven’t filled in their name yet.'
  return null
}

/** "Send photos" on an entry (tracker row 72): a link for one other parent, or a friend by name
 *  (row 147). */
export default function SendPhotos({ entryId, photoIds, readOnly, plan, onChanged }: Props) {
  const [open, setOpen] = useState(false)
  const { refreshUser } = useAuth()
  // Nothing ticked to start: sending is permanent and leaves the family, so each photo
  // is a deliberate pick (design/00-vision.md point 3).
  const [ticked, setTicked] = useState<Set<string>>(() => new Set())
  // Who to send to once the sender has a name: a friend, or whoever gets the link.
  const [needsName, setNeedsName] = useState<Friend | 'link' | null>(null)
  const friends = useNamedFriends(open)
  const [shares, setShares] = useState<PhotoShare[]>([])
  const [made, setMade] = useState<PhotoShare | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [copied, setCopied] = useState(false)

  const load = useCallback(async () => {
    try {
      const list = await api.photoShares.list(entryId)
      setShares(list)
      // Turned off or opened elsewhere: not one to copy any more.
      setMade((m) => (list.some((s) => s.id === m?.id && s.state !== 'open') ? null : m))
    } catch {
      // The links list is a convenience; sending still works without it.
    }
  }, [entryId])

  useEffect(() => {
    let cancelled = false
    api.photoShares.list(entryId)
      .then((list) => { if (!cancelled) setShares(list) })
      .catch(() => { /* a convenience: sending still works without it */ })
    return () => { cancelled = true }
  }, [entryId])

  // The bell led to this entry while it was on screen: somebody else sent photos from it.
  useEffect(() => onShowEntry(entryId, () => void load()), [entryId, load])

  function toggle(id: string) {
    setTicked((cur) => {
      const next = new Set(cur)
      if (next.has(id)) next.delete(id)
      else if (next.size < MAX_SEND) next.add(id)
      return next
    })
  }

  async function send(to: Friend | 'link') {
    setError('')
    setBusy(true)
    try {
      const picked = photoIds.filter((id) => ticked.has(id))
      const share = await (to === 'link' ? api.photoShares.create(entryId, picked) : api.photoShares.create(entryId, picked, to.id))
      setMade(share)
      setCopied(false)
      setShares((cur) => [share, ...cur.filter((s) => s.id !== share.id)])
      setOpen(false)
      setTicked(new Set()) // each send is its own pick: the next may be for somebody else
      setNeedsName(null)
      onChanged?.()
    } catch (e: unknown) {
      if (e instanceof ApiError && e.code === 'display_name_required') {
        // They read who sent the photos, so the sender needs a name first.
        setNeedsName(to)
      } else {
        setError(limitMessage(e, plan) ?? friendProblem(e, to) ?? 'Something went wrong. Please try again.')
      }
    } finally {
      setBusy(false)
    }
  }

  async function saveNameAndSend(name: string, to: Friend | 'link') {
    setError('')
    setBusy(true)
    try {
      await api.auth.updateProfile({ display_name: name })
      refreshUser().catch(() => undefined)
    } catch {
      setError('Something went wrong. Please try again.')
      setBusy(false)
      return
    }
    await send(to)
  }

  async function turnOff(id: string) {
    if (!window.confirm('Turn off this link? It will stop working.')) return
    setError('')
    try {
      await api.photoShares.turnOff(id)
      if (made?.id === id) setMade(null)
      onChanged?.()
      await load()
    } catch {
      setError('Something went wrong. Please try again.')
    }
  }

  async function copy(url: string) {
    try {
      await navigator.clipboard.writeText(url)
      setCopied(true)
    } catch {
      // The link is still on screen to copy by hand.
    }
  }

  const full = ticked.size >= MAX_SEND

  return (
    // A part of the entry's Photos section, not a section of its own.
    <div style={{ marginTop: '1rem' }}>
      <button type="button" className="btn btn-secondary" disabled={readOnly} onClick={() => setOpen((o) => !o)}>
        Send photos
      </button>

      {open && (
        <div className="card" style={{ marginTop: '0.75rem' }}>
          <p style={{ marginTop: 0 }}>Pick the photos to send to another parent.</p>
          {photoIds.length > MAX_SEND && <p>{`You can send up to ${MAX_SEND} photos in one link.`}</p>}
          <ul className="photo-grid">
            {photoIds.map((id, i) => (
              <li key={id}>
                <label>
                  <input
                    type="checkbox"
                    checked={ticked.has(id)}
                    disabled={!ticked.has(id) && full}
                    onChange={() => toggle(id)}
                    aria-label={`Photo ${i + 1}`}
                  />
                  <PhotoThumbnail photoId={id} alt="" className="thumbnail" />
                </label>
              </li>
            ))}
          </ul>
          {friends.length > 0 && (
            <>
              <div className="friend-picks">
                {friends.map((f) => (
                  <button key={f.id} type="button" className="btn btn-secondary" disabled={busy || ticked.size === 0} onClick={() => send(f)}>
                    Send to {f.name}
                  </button>
                ))}
              </div>
              <p className="talk-note" style={{ marginBottom: '0.75rem' }}>
                A friend gets their own copy at once, which can’t be taken back. For anybody else, make a link.
              </p>
            </>
          )}
          <button type="button" className="btn btn-primary" disabled={busy || ticked.size === 0} onClick={() => send('link')}>
            Make link
          </button>
          {needsName && (
            <DisplayNameForm
              submitLabel={needsName === 'link' ? 'Save and make link' : 'Save and send'}
              busy={busy}
              onSubmit={(name) => saveNameAndSend(name, needsName)}
            />
          )}
        </div>
      )}

      {error && <p className="error-message" role="alert" style={{ marginTop: '0.5rem' }}>{error}</p>}

      {made?.url_token && (
        <div className="card" style={{ marginTop: '0.75rem' }}>
          <label>
            Link
            <input type="text" readOnly value={linkFor(made.url_token)} onFocus={(e) => e.currentTarget.select()} />
          </label>
          <button type="button" className="btn btn-secondary" onClick={() => copy(linkFor(made.url_token as string))}>
            {copied ? 'Copied' : 'Copy link'}
          </button>
          <p style={{ marginBottom: 0 }}>For one person. Whoever opens it first gets the photos.</p>
          <p style={{ margin: 0, color: 'var(--text-muted)' }}>It works for 7 days.</p>
        </div>
      )}

      {shares.length > 0 && (
        <ul style={{ listStyle: 'none', padding: 0, marginTop: '0.75rem' }}>
          {shares.map((s) => (
            <li key={s.id} style={{ display: 'flex', gap: '0.75rem', alignItems: 'center', marginBottom: '0.25rem' }}>
              <span>{s.photo_count === 1 ? '1 photo' : `${s.photo_count} photos`}</span>
              <span style={{ color: 'var(--text-muted)' }}>{shareStatus(s)}</span>
              {s.state === 'open' && s.url_token && s.id !== made?.id && (
                <button type="button" className="btn btn-secondary" onClick={() => copy(linkFor(s.url_token as string))}>
                  Copy link
                </button>
              )}
              {s.state === 'open' && (
                <button type="button" className="btn btn-secondary" onClick={() => turnOff(s.id)}>
                  Turn off
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

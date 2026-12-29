'use client'

import Link from 'next/link'
import { useEffect, useEffectEvent, useId, useRef, useState } from 'react'
import { api, ApiError, type EntryStatus, type Person } from '@/lib/api'
import { tagProblem } from '@/lib/tags'
import { listNames, onShowTags } from '@/lib/talk'

interface Props {
  entryId: string
  tags: Person[]
  status: EntryStatus
  canEdit: boolean
  /** The owner's plan no longer covers this diary. Taking a tag off still works. */
  readOnly: boolean
  userId: string
  /** The reader has this entry by their tag alone. */
  outside?: boolean
  onChange: (tags: Person[]) => void
}

const NOT_YET: Partial<Record<EntryStatus, string>> = {
  draft: ' They can’t see it until you publish it for everyone.',
  just_us: ' They can’t see it while it is just for us.',
}

/** Row 148: "With Kate and Sam", and for those who can edit the entry, who that is. A friend
 *  tagged here can open this one entry; nothing in the entry's text does that. */
export function EntryTags({ entryId, tags, status, canEdit, readOnly, userId, outside = false, onChange }: Props) {
  const [open, setOpen] = useState(false)
  const [friends, setFriends] = useState<Person[] | null>(null)
  const [loadFailed, setLoadFailed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const panelId = useId()
  const opener = useRef<HTMLButtonElement>(null)
  const mine = tags.some((p) => p.id === userId)

  // Led here from a deleted comment: from this page, or from the Feed by "#tags".
  const ledHere = useEffectEvent(() => {
    if (!canEdit) return
    if (!open) toggle()
    opener.current?.focus()
    opener.current?.scrollIntoView({ block: 'center' })
  })
  useEffect(() => {
    if (window.location.hash === '#tags') void Promise.resolve().then(() => ledHere())
    return onShowTags(entryId, () => ledHere())
  }, [entryId])

  if (tags.length === 0 && !canEdit) return null

  async function load() {
    setLoadFailed(false)
    try {
      setFriends(await api.entries.taggable(entryId))
    } catch {
      setLoadFailed(true)
    }
  }

  function toggle() {
    if (!open) void load()
    setOpen(!open)
    setError('')
  }

  async function change(work: () => Promise<Person[]>) {
    setBusy(true)
    setError('')
    try {
      onChange(await work())
    } catch (e: unknown) {
      setError(tagProblem(e) ?? 'That was not saved. Try again.')
    } finally {
      setBusy(false)
    }
  }

  const takeOff = (id: string) =>
    change(async () => {
      try {
        await api.entries.untag(entryId, id)
      } catch (e: unknown) {
        if (!(e instanceof ApiError && e.status === 404)) throw e // gone already
      }
      return tags.filter((p) => p.id !== id)
    })

  function removeMine() {
    if (confirm(outside ? 'Remove your tag? You won’t be able to open this entry any more.' : 'Remove your tag?')) void takeOff(userId)
  }

  // Somebody another editor tagged may be no friend of this one, who can still take them off.
  const others = tags.filter((t) => !friends?.some((f) => f.id === t.id))
  const picks = friends && [...others, ...friends]

  return (
    <div className="entry-tags">
      <div className="entry-tags-line">
        {tags.length > 0 && <span>With {listNames(tags.map((p) => p.name))}</span>}
        {canEdit && (
          <button ref={opener} type="button" className="talk-action" aria-expanded={open} aria-controls={open ? panelId : undefined} onClick={toggle}>
            Tag someone
          </button>
        )}
        {!canEdit && mine && (
          <button type="button" className="talk-action" disabled={busy} onClick={removeMine}>Remove my tag</button>
        )}
      </div>
      {open && (
        <div id={panelId} role="group" aria-label="Tag someone" className="card entry-tags-panel">
          {loadFailed ? (
            <p>
              Your friends could not be loaded.{' '}
              <button type="button" className="talk-link" onClick={load}>Try again</button>
            </p>
          ) : !picks ? (
            <p>Loading…</p>
          ) : (
            <>
              {friends.length === 0 && (
                <p>Add people under <Link href="/profile/friends">Friends and family</Link> first. Then you can tag them here.</p>
              )}
              {picks.length > 0 && (
                <>
                  <div className="friend-picks">
                    {picks.map((p) => {
                      const on = tags.some((t) => t.id === p.id)
                      return (
                        <button
                          key={p.id}
                          type="button"
                          className={`btn ${on ? 'btn-primary' : 'btn-secondary'}`}
                          aria-pressed={on}
                          disabled={busy || (readOnly && !on)}
                          onClick={() => void (on ? takeOff(p.id) : change(() => api.entries.tag(entryId, p.id)))}
                        >
                          {p.name}
                        </button>
                      )
                    })}
                  </div>
                  <p className="talk-note">
                    They see this entry, its photos and all its comments, and nothing else in the diary. You can take the tag off again, but photos they saved stay with them.{NOT_YET[status]}
                  </p>
                </>
              )}
            </>
          )}
        </div>
      )}
      {error && <p className="error-message" role="alert">{error}</p>}
    </div>
  )
}

'use client'

import Link from 'next/link'
import { useEffect, useEffectEvent, useId, useRef, useState } from 'react'
import { api, type Audience, type EntryStatus, type Person, type WhoCanSeeList } from '@/lib/api'
import { CONFIRM_EVERYONE, CONFIRM_PRIVATE } from '@/lib/entryAudience'
import { isUntagged } from '@/lib/tags'
import { onShowEntry, onShowTags, plural, showEntry } from '@/lib/talk'

interface Props {
  entryId: string
  diaryId: string
  status: EntryStatus
  tags: Person[]
  /** Goes up when photos were sent from this page: the list is asked for again. */
  sends: number
  /** Who it is for can't be changed now. Taking somebody off still works. */
  disabled: boolean
  onTags: (tags: Person[]) => void
  onAudience: (audience: Audience) => void
}

const ONLY_EDITORS = 'Only you and the people who can edit this diary can see it now.'

function inShort({ status, people, members, outside }: WhoCanSeeList): string {
  if (status !== 'published') {
    return members?.every((m) => !m.can_edit) ? 'only you' : 'you and the people who can edit this diary'
  }
  if (people === 1) return 'only you'
  const guests = outside.filter((o) => o.can_see_now).length
  return `${people} people${guests > 0 ? `, ${guests} from outside the diary` : ''}`
}

/** Row 152: who can see this entry, for its owner and editors, and closing it to somebody. */
export function WhoCanSee({ entryId, diaryId, status, tags, sends, disabled, onTags, onAudience }: Props) {
  const [open, setOpen] = useState(false)
  const [answer, setAnswer] = useState<WhoCanSeeList | null>(null)
  const [failed, setFailed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const id = useId()
  const opener = useRef<HTMLButtonElement>(null)
  const asked = useRef(0)
  const telling = useRef(false)
  const tagged = tags.map((p) => p.id).join()
  // An answer about who it was for before says nothing of who sees it now.
  const list = answer?.status === status ? answer : null

  /** The page and the list beside the photos show the entry as it is now. */
  function tellPage() {
    telling.current = true
    showEntry(entryId)
    telling.current = false
  }

  async function load() {
    const mine = ++asked.current
    const got = await api.entries.whoCanSee(entryId).catch(() => null)
    if (mine !== asked.current) return // asked again since
    setAnswer(got)
    // The other parent changed who it is for meanwhile. Until the page knows, there is no list.
    setFailed(got?.status !== status)
    if (got && got.status !== status) tellPage()
  }

  const reload = useEffectEvent(() => void load())
  useEffect(() => reload(), [entryId, status, tagged, sends])
  // A notice about it was tapped: the other parent sent photos, say.
  useEffect(() => onShowEntry(entryId, () => { if (!telling.current) reload() }), [entryId])

  // Led here from a deleted comment: from this page, or from the Feed by "#tags".
  const ledHere = useEffectEvent(() => {
    if (!open) toggle()
    opener.current?.focus()
    opener.current?.scrollIntoView({ block: 'start' })
  })
  useEffect(() => {
    if (window.location.hash === '#tags') void Promise.resolve().then(() => ledHere())
    return onShowTags(entryId, () => ledHere())
  }, [entryId])

  function toggle() {
    if (!open) void load()
    setOpen(!open)
    setError('')
  }

  async function change(work: () => Promise<void>) {
    setBusy(true)
    setError('')
    try {
      await work()
      await load()
    } catch {
      setError('That was not changed. Try again.')
    } finally {
      setBusy(false)
    }
  }

  function remove(person: Person) {
    if (!confirm(`${person.name} will no longer be able to open this entry. Anything they saved stays with them.`)) return
    void change(async () => {
      try {
        await api.entries.untag(entryId, person.id)
      } catch (e: unknown) {
        if (!isUntagged(e)) throw e
      }
      onTags(tags.filter((p) => p.id !== person.id))
    })
  }

  function turnOff(shareId: string) {
    if (!confirm('Turn off this link? It will stop working.')) return
    void change(async () => {
      await api.photoShares.turnOff(shareId)
      tellPage()
    })
  }

  const isPrivate = status === 'just_us'
  const NOT_NOW = ' · can’t see it now'

  const part = (name: string, title: string, children: React.ReactNode) => (
    <section aria-labelledby={`${id}-${name}`}>
      <h2 id={`${id}-${name}`}>{title}</h2>
      {children}
    </section>
  )

  return (
    <div className="who-sees">
      <button
        ref={opener}
        type="button"
        className="talk-action"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={toggle}
      >
        Who can see this{list && `: ${inShort(list)}`}
      </button>
      {open && (
        <div id={id} role="group" aria-label="Who can see this" className="card">
          {!list ? (
            failed ? (
              <p>
                This could not be loaded.{' '}
                <button type="button" className="talk-link" onClick={() => void load()}>Try again</button>
              </p>
            ) : <p>Loading…</p>
          ) : (
            <>
              {status !== 'published' && (
                <p>{ONLY_EDITORS}{status === 'draft' && ' The others will once it is published for everyone.'}</p>
              )}
              {part('inside', 'In the diary', (
                <>
                  <ul>
                    {!list.members && <li>{list.owner.name}, whose diary it is</li>}
                    <li>You</li>
                    {list.members?.map((m) => (
                      <li key={m.person.id}>{m.person.name}{m.can_edit ? ' · can edit' : status !== 'published' && NOT_NOW}</li>
                    ))}
                    {!list.members && list.others > 0 && <li>{plural(list.others, 'other')}</li>}
                  </ul>
                  {list.invited > 0 && (
                    <p>
                      {list.invited} more {list.invited === 1 ? 'is' : 'are'} invited
                      {status === 'published' && ', and will see it once they join'}.
                    </p>
                  )}
                  {list.members && <Link href={`/diaries/${diaryId}/sharing`}>Manage sharing</Link>}
                </>
              ))}
              {part('outside', 'From outside the diary: this entry only', list.outside.length === 0 ? <p>Nobody.</p> : (
                <ul>
                  {list.outside.map(({ person, tagged_by, by_you, can_see_now }) => (
                    <li key={person.id}>
                      <span>{person.name} · tagged{by_you ? ' by you' : tagged_by ? ` by ${tagged_by}` : ''}{!can_see_now && NOT_NOW}</span>
                      <button type="button" className="btn btn-secondary" aria-label={`Remove ${person.name}`} disabled={busy} onClick={() => remove(person)}>
                        Remove
                      </button>
                    </li>
                  ))}
                </ul>
              ))}
              {list.sent.length > 0 && part('sent', 'Were sent photos from this entry', (
                <>
                  <ul>
                    {list.sent.map(({ name, photos, share_id }, i) => (
                      <li key={share_id ?? i}>
                        <span>{share_id ? 'A link nobody has opened yet' : (name ?? 'Somebody')} · {plural(photos, 'photo')}</span>
                        {share_id && (
                          <button type="button" className="btn btn-secondary" disabled={busy} onClick={() => turnOff(share_id)}>Turn off</button>
                        )}
                      </li>
                    ))}
                  </ul>
                  {list.sent.some((s) => !s.share_id) && <p>They have their own copies, which can’t be taken back.</p>}
                </>
              ))}
            </>
          )}
          {status !== 'draft' && (
            <button
              type="button"
              className="btn btn-secondary"
              disabled={disabled}
              onClick={() => {
                if (confirm(isPrivate ? CONFIRM_EVERYONE : CONFIRM_PRIVATE)) onAudience(isPrivate ? 'everyone' : 'us')
              }}
            >
              {isPrivate ? 'Share with everyone' : 'Make it just for us'}
            </button>
          )}
          {error && <p className="error-message" role="alert">{error}</p>}
        </div>
      )}
    </div>
  )
}

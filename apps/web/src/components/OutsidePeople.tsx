'use client'

import Link from 'next/link'
import { useCallback, useEffect, useState } from 'react'
import { api, type Outsider } from '@/lib/api'
import { formatDay } from '@/lib/date'
import { isUntagged } from '@/lib/tags'
import { plural } from '@/lib/talk'

interface Props {
  diaryId: string
  /** Who is in the diary now: when it changes, so may this list. */
  members: string
}

type TaggedIn = Outsider['entries'][number]

/** Row 152: everybody from outside the diary who is tagged in it, for its owner to close it to. */
export function OutsidePeople({ diaryId, members }: Props) {
  const [people, setPeople] = useState<Outsider[] | null>(null)
  const [failed, setFailed] = useState(false)
  const [open, setOpen] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const load = useCallback(
    () =>
      api.sharing.outside(diaryId).then(
        (found) => { setPeople(found); setFailed(false) },
        () => setFailed(true),
      ),
    [diaryId],
  )
  useEffect(() => { void load() }, [load, members])

  /** Takes them off these entries, on the server and then here. */
  async function close(them: Outsider, gone: TaggedIn[], work: () => Promise<void>) {
    setBusy(true)
    setError('')
    try {
      try {
        await work()
      } catch (e: unknown) {
        if (!isUntagged(e)) throw e
      }
      setPeople((all) =>
        (all ?? []).flatMap((p) => {
          if (p.person.id !== them.person.id) return [p]
          const left = p.entries.filter((e) => !gone.some((g) => g.entry_id === e.entry_id))
          return left.length > 0 ? [{ ...p, entries: left }] : []
        }),
      )
    } catch {
      setError('That was not changed. Try again.')
    } finally {
      setBusy(false)
    }
  }

  function removeFrom(them: Outsider, entry: TaggedIn) {
    if (!confirm(`${them.person.name} will no longer be able to open this entry. Anything they saved stays with them.`)) return
    void close(them, [entry], () => api.entries.untag(entry.entry_id, them.person.id))
  }

  function removeFromAll(them: Outsider) {
    const question = `Remove ${them.person.name} from all ${them.entries.length} entries? They won’t be able to open any of them. Anything they saved stays with them. This doesn’t remove them from your friends.`
    if (confirm(question)) void close(them, them.entries, () => api.sharing.removeOutside(diaryId, them.person.id))
  }

  return (
    <section className="who-sees" style={{ marginTop: '1.5rem' }}>
      <h2>From outside the diary</h2>
      {failed ? (
        <p>
          This could not be loaded.{' '}
          <button type="button" className="talk-link" onClick={() => void load()}>Try again</button>
        </p>
      ) : !people ? (
        <p>Loading…</p>
      ) : people.length === 0 ? (
        <p>Nobody from outside the diary is tagged in it.</p>
      ) : (
        <>
          <p>They are tagged, and see only these entries.</p>
          {people.map((them) => {
            const { id, name } = them.person
            const isOpen = open === id
            return (
              <div key={id}>
                <button type="button" className="talk-action" aria-expanded={isOpen} onClick={() => setOpen(isOpen ? null : id)}>
                  {name}: {plural(them.entries.length, 'entry', 'entries')}
                </button>
                {isOpen && (
                  <div className="card">
                    <ul aria-label={`Entries ${name} is tagged in`}>
                      {them.entries.map((entry) => {
                        const title = entry.title ?? '(no title)'
                        return (
                          <li key={entry.entry_id}>
                            <span>
                              <Link href={`/entries/${entry.entry_id}`}>{title}</Link> · {formatDay(entry.entry_date)}
                              {!entry.can_see_now && ' · can’t see it now'}
                            </span>
                            <button type="button" className="btn btn-secondary" aria-label={`Remove ${name} from ${title}`} disabled={busy} onClick={() => removeFrom(them, entry)}>
                              Remove
                            </button>
                          </li>
                        )
                      })}
                    </ul>
                    {them.entries.length > 1 && (
                      <button type="button" className="btn btn-secondary" disabled={busy} onClick={() => removeFromAll(them)}>
                        Remove {name} from all
                      </button>
                    )}
                  </div>
                )}
              </div>
            )
          })}
        </>
      )}
      {error && <p className="error-message" role="alert">{error}</p>}
      <p className="talk-note">
        <Link href={`/diaries/${diaryId}/wish-lists`}>Wish lists</Link>,{' '}
        <Link href={`/diaries/${diaryId}/invitations`}>invitations</Link> and{' '}
        <Link href={`/diaries/${diaryId}/photo-requests`}>photo requests</Link> open for anybody who has the link, so there is no
        list of people for those.
      </p>
    </section>
  )
}

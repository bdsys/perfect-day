'use client'

import { useCallback, useEffect, useState } from 'react'
import Link from 'next/link'
import { useParams, useRouter } from 'next/navigation'
import AppHeader from '@/components/AppHeader'
import DisplayNameForm from '@/components/DisplayNameForm'
import MyPollAnswers from '@/components/MyPollAnswers'
import PartyFormFields, { EMPTY_PARTY_FORM, formToBody, partyFormReady, partyToForm } from '@/components/PartyFormFields'
import PartyQuestionsEditor from '@/components/PartyQuestionsEditor'
import PollResults from '@/components/PollResults'
import PublicLinkBox from '@/components/PublicLinkBox'
import RsvpForm from '@/components/RsvpForm'
import { api, ApiError, type Diary, type Party, type RsvpIn, type WishListSummary } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { formatClockTime, formatListDate } from '@/lib/date'
import { partyErrorMessage } from '@/lib/partyErrors'
import { limitMessage, readOnlyBanner } from '@/lib/plan'
import { ownerLabel } from '@/lib/ownerName'

const LOAD_ERROR_COPY = { not_found: "This invitation isn't available any more." }

const ANSWER_LABEL = { yes: 'Yes', no: 'No', maybe: 'Maybe' }

export default function InvitationPage() {
  const { diaryId, partyId } = useParams<{ diaryId: string; partyId: string }>()
  const { user, loading: authLoading, refreshUser } = useAuth()
  const router = useRouter()
  const [diary, setDiary] = useState<Diary | null>(null)
  const [party, setParty] = useState<Party | null>(null)
  const [wishLists, setWishLists] = useState<WishListSummary[]>([])
  const [form, setForm] = useState(EMPTY_PARTY_FORM)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  // 'owner': the signed-in owner is asked for a name; 'editor': told to ask the owner.
  const [needsName, setNeedsName] = useState<'owner' | 'editor' | null>(null)

  useEffect(() => {
    if (!authLoading && !user) router.replace('/login')
  }, [user, authLoading, router])

  // The details form is reset only on the first load and after "Save details", so typing
  // in it survives every other action (an RSVP, removing an answer, cancel, the link).
  const take = useCallback((p: Party) => setParty(p), [])

  const reload = useCallback(async () => {
    take(await api.parties.get(partyId))
  }, [partyId, take])

  // Keyed on the person, not the user object: refreshUser (after a name change) hands out
  // a new object, and re-running this load mid-publish wrote the old Draft over the result.
  const userId = user?.id
  useEffect(() => {
    if (!userId || !diaryId || !partyId) return
    ;(async () => {
      try {
        const [d, p, l] = await Promise.all([
          api.diaries.get(diaryId),
          api.parties.get(partyId),
          api.wishLists.list(diaryId).catch(() => [] as WishListSummary[]),
        ])
        setDiary(d)
        setWishLists(l)
        take(p)
        setForm(partyToForm(p))
      } catch (e: unknown) {
        setError(partyErrorMessage(e, 'Failed to load the invitation', LOAD_ERROR_COPY))
      } finally {
        setLoading(false)
      }
    })()
  }, [userId, diaryId, partyId, take])

  async function run(action: () => Promise<void>): Promise<boolean> {
    setError('')
    setBusy(true)
    try {
      await action()
      return true
    } catch (e: unknown) {
      setError(limitMessage(e, diary?.plan) ?? partyErrorMessage(e))
      // The parent changed the questions: fetch the new ones; the form keeps its other fields.
      if (e instanceof ApiError && e.code === 'invalid_poll') await reload().catch(() => undefined)
      return false
    } finally {
      setBusy(false)
    }
  }

  const change = (call: () => Promise<Party>) => run(async () => take(await call()))

  const publish = () =>
    run(async () => {
      try {
        take(await api.parties.publish(partyId))
        setNeedsName(null)
      } catch (e) {
        if (e instanceof ApiError && e.code === 'display_name_required') {
          setNeedsName(e.details?.caller_is_owner ? 'owner' : 'editor')
          return
        }
        throw e
      }
    })

  // The header shows the signed-in user's name: refresh it after the name changes.
  // Best effort: the name is saved either way, and the next page load shows it.
  const refreshHeader = () => refreshUser().catch(() => undefined)

  const saveNameAndPublish = (name: string) =>
    run(async () => {
      await api.auth.updateProfile({ display_name: name })
      void refreshHeader()
      take(await api.parties.publish(partyId))
      setNeedsName(null)
    })

  const changeName = (name: string) =>
    run(async () => {
      await api.auth.updateProfile({ display_name: name })
      void refreshHeader()
      await reload()
    })

  const saveDetails = (ev: React.FormEvent) => {
    ev.preventDefault()
    return run(async () => {
      const saved = await api.parties.update(partyId, formToBody(form, !!party && form.gift !== partyToForm(party).gift))
      take(saved)
      setForm(partyToForm(saved))
    })
  }

  const cancelParty = () => {
    if (!party || !confirm(`Cancel ${party.title}? People with the link will see that it is cancelled.`)) return
    return change(() => api.parties.cancel(partyId))
  }

  const removeParty = () => {
    if (!party || !confirm(`Delete ${party.title}? Its link and every answer are removed.`)) return
    return run(async () => {
      await api.parties.remove(partyId)
      router.push(`/diaries/${diaryId}/invitations`)
    })
  }

  const removeRsvp = (rsvpId: string, name: string) => {
    if (!confirm(`Remove ${name}'s answer?`)) return
    return run(async () => {
      await api.parties.removeRsvp(rsvpId)
      await reload()
    })
  }

  const unpublish = () => {
    if (!confirm("People with the link, and anyone who answered through it, won't be able to open it any more. Publishing again makes a new link you'll need to send again.")) return
    return change(() => api.parties.unpublish(partyId))
  }

  const saveMyRsvp = (body: RsvpIn) => change(() => api.parties.rsvp(partyId, body))

  const deleteMyRsvp = () =>
    run(async () => {
      await api.parties.deleteMyRsvp(partyId)
      await reload()
    })

  if (authLoading || loading) return <div className="loading">Loading…</div>
  if (!user) return null

  const manager = diary != null && diary.role !== 'viewer'
  const readOnly = manager && (diary?.plan?.read_only ?? false)
  const published = party?.status === 'published'
  const rsvps = party?.rsvps ?? []
  const count = (a: string) => rsvps.filter((r) => r.answer === a).length
  const mine = party?.my_rsvp ?? null

  return (
    <>
      <AppHeader />
      <div className="container" style={{ paddingTop: '1.5rem' }}>
        <p>
          <Link href={`/diaries/${diaryId}/invitations`}>← Invitations</Link>
        </p>
        {error && <p className="error-message" role="alert" style={{ marginBottom: '1rem' }}>{error}</p>}
        {party && (
          <>
            <h1 className="page-title">{party.title}</h1>
            <p>
              {formatListDate(party.party_date)}
              {` · ${formatClockTime(party.start_time)}${party.end_time ? ` – ${formatClockTime(party.end_time)}` : ''}`}
              {manager && ` · ${published ? 'Published' : 'Draft'}`}
            </p>
            {party.cancelled && <p><strong>This party is cancelled</strong></p>}
            {!manager && !party.cancelled && party.coming > 0 && <p>{`${party.coming} coming`}</p>}

            {!manager && !party.cancelled && (
              <>
                {party.place && <p>{party.place}</p>}
                {party.address && <p>{party.address}</p>}
                {party.note && <p>{party.note}</p>}
                {party.rsvp_by && <p>{`RSVP by ${formatListDate(party.rsvp_by)}`}</p>}
                {party.no_gifts && <p>No gifts, please</p>}
                {party.wish_list && (
                  <p>
                    Wish list: <Link href={`/diaries/${diaryId}/wish-lists/${party.wish_list.id}`}>{party.wish_list.title}</Link>
                  </p>
                )}
              </>
            )}

            {readOnly && (
              <div className="error-message" style={{ marginBottom: '1rem' }}>
                <p style={{ margin: 0 }}>{readOnlyBanner(diary?.plan?.plan_name ?? null)}</p>
                <Link href="/plans" className="plan-upgrade">Upgrade now</Link>
              </div>
            )}

            {manager && (
              <>
                <div style={{ display: 'flex', gap: '0.5rem', marginBottom: '1rem', flexWrap: 'wrap' }}>
                  {published ? (
                    <button type="button" className="btn btn-secondary" onClick={unpublish} disabled={busy}>
                      Unpublish
                    </button>
                  ) : (
                    <button type="button" className="btn btn-primary" onClick={publish} disabled={busy || readOnly}>
                      Publish
                    </button>
                  )}
                  {party.cancelled ? (
                    <button type="button" className="btn btn-secondary" onClick={() => change(() => api.parties.uncancel(partyId))} disabled={busy || readOnly}>
                      Undo cancel
                    </button>
                  ) : (
                    <button type="button" className="btn btn-secondary" onClick={cancelParty} disabled={busy}>
                      Cancel party
                    </button>
                  )}
                  <button type="button" className="btn btn-secondary" onClick={removeParty} disabled={busy}>
                    Delete invitation
                  </button>
                </div>

                {needsName === 'editor' && (
                  <p role="status">{`Ask ${ownerLabel(diary?.owner_name)} to publish this invitation. Perfect Day will ask them for their name.`}</p>
                )}
                {needsName === 'owner' && (
                  <DisplayNameForm submitLabel="Save and publish" busy={busy} onSubmit={saveNameAndPublish} />
                )}

                {published && (
                  <PublicLinkBox
                    link={party.link}
                    sharedBy={party.shared_by}
                    noun="invitation"
                    busy={busy}
                    readOnly={readOnly}
                    onLinkOff={() => change(() => api.parties.linkOff(partyId))}
                    onNewLink={() => change(() => api.parties.newLink(partyId))}
                    onError={setError}
                    sentTo={party.sent_to ?? []}
                    onSend={async (id) => take(await api.parties.send(partyId, id))}
                    onChangeName={diary?.role === 'owner' ? changeName : undefined}
                  />
                )}

                <form onSubmit={saveDetails} aria-label="Invitation details" style={{ marginBottom: '1.5rem' }}>
                  <PartyFormFields value={form} onChange={setForm} wishLists={wishLists} attached={party.wish_list} />
                  <button type="submit" className="btn btn-primary" disabled={busy || readOnly || !partyFormReady(form)}>
                    Save details
                  </button>
                </form>

                <PartyQuestionsEditor party={party} readOnly={readOnly} onChanged={take} />

                {(party.guest_photo_count ?? 0) > 0 && (
                  <p>
                    <Link href={`/photo-inbox?diary=${diaryId}`}>
                      {`${party.guest_photo_count} photo${party.guest_photo_count === 1 ? '' : 's'} from guests`}
                    </Link>
                  </p>
                )}

                <section style={{ marginBottom: '1.5rem' }}>
                  <h2>Answers</h2>
                  {rsvps.length === 0 ? (
                    <p>No answers yet.</p>
                  ) : (
                    <>
                      {party.coming > 0 && <p>{`${party.coming} coming`}</p>}
                      <p>{`Yes: ${count('yes')} · Maybe: ${count('maybe')} · No: ${count('no')}`}</p>
                      <table>
                        <thead>
                          <tr><th>Name</th><th>Answer</th><th>Adults</th><th>Children</th><th>Food note</th><th /></tr>
                        </thead>
                        <tbody>
                          {rsvps.map((r) => (
                            <tr key={r.id}>
                              <td>{r.name}</td>
                              <td>{ANSWER_LABEL[r.answer]}</td>
                              <td>{r.adults}</td>
                              <td>{r.children}</td>
                              <td>{r.food_note}</td>
                              <td>
                                <button type="button" className="btn btn-secondary" onClick={() => removeRsvp(r.id, r.name)} disabled={busy}>
                                  Remove
                                </button>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </>
                  )}
                </section>

                <PollResults questions={party.questions} rsvps={rsvps} />
              </>
            )}

            {published && party.cancelled && mine && (
              <section>
                <h2>Your answer</h2>
                <button type="button" className="btn btn-secondary" onClick={deleteMyRsvp} disabled={busy}>
                  Delete my answer
                </button>
              </section>
            )}

            {published && !party.cancelled && (
              <section>
                <h2>Your answer</h2>
                {party.rsvp_open ? (
                  <RsvpForm
                    key={mine?.id ?? 'none'}
                    initial={mine && { answer: mine.answer, adults: mine.adults, children: mine.children, food_note: mine.food_note, poll: mine.poll }}
                    questions={party.questions}
                    askName={false}
                    seenBy={party.shared_by}
                    busy={busy}
                    onSubmit={saveMyRsvp}
                    onDelete={deleteMyRsvp}
                  />
                ) : (
                  <>
                    <p>RSVPs are closed.</p>
                    {mine && mine.answer !== 'no' && <MyPollAnswers questions={party.questions} poll={mine.poll} />}
                    {mine && (
                      <button type="button" className="btn btn-secondary" onClick={deleteMyRsvp} disabled={busy}>
                        Delete my answer
                      </button>
                    )}
                  </>
                )}
              </section>
            )}
          </>
        )}
      </div>
    </>
  )
}

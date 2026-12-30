'use client'

import Link from 'next/link'
import { useCallback, useEffect, useRef, useState } from 'react'
import DisplayNameForm from '@/components/DisplayNameForm'
import { GifComment } from '@/components/GifComment'
import { GifPicker } from '@/components/GifPicker'
import { MentionBox } from '@/components/MentionBox'
import { NamedText } from '@/components/NamedText'
import { PersonAvatar } from '@/components/PersonAvatar'
import { api, ApiError, type Mentionable, type Reaction, type ReactionKind, type Talk, type TalkComment } from '@/lib/api'
import { whoIsTagged } from '@/lib/audience'
import { useAuth } from '@/lib/auth-context'
import type { Gif } from '@/lib/klipy'
import { picksIn } from '@/lib/mention'
import { useShowGifs } from '@/lib/use-show-gifs'
import { tagProblem } from '@/lib/tags'
import { listNames, onShowComments, plural, REACTIONS, reactionSummary, showEntry, showTags, timeAgo } from '@/lib/talk'

const MAX_CHARS = 2000
const MAX_MENTIONS = 10
/** Long enough for the click that follows a tap to land before anything on screen moves. */
const AFTER_TAP_MS = 300

interface Props {
  entryId: string
  /** What the Feed already knows; the comments load when they are opened. */
  start?: { reactions: Reaction[]; comments: number }
  /** The entry's own page: loads itself and can't be closed. */
  alwaysOpen?: boolean
  /** Only the diary's owner and editors see this entry. */
  justUs?: boolean
  /** Who is tagged, as one text: when it changes, so may who sees the comments (row 148). */
  tagged?: string
}

const needsName = (e: unknown) => e instanceof ApiError && e.code === 'display_name_required'
/** The comment asked about has been deleted, by its writer or the diary's owner. */
const isGone = (e: unknown) => e instanceof ApiError && e.code === 'invalid_cursor'

function sendProblem(e: unknown): string {
  const status = e instanceof ApiError ? e.status : null
  if (e instanceof ApiError && e.code === 'mentions_changed') {
    return 'Who can see this entry has changed, so your comment was not sent. Type @ and pick the names again.'
  }
  if (status === 429) return 'That was a lot of comments. Wait a minute, then send it again.'
  if (status === 404) return 'This entry is no longer shared, so your comment was not sent.'
  return tagProblem(e) ?? 'Your comment was not sent. Try again.'
}

const stillTagged = (names: string[]) =>
  `${listNames(names)} ${names.length === 1 ? 'is' : 'are'} still tagged, and can still open this entry.`

/** Reactions and comments on one entry (row 122), for everyone who sees it. */
export function EntryTalk({ entryId, start, alwaysOpen = false, justUs = false, tagged }: Props) {
  const { refreshUser } = useAuth()
  const gifsByThemselves = useShowGifs()
  const [reactions, setReactions] = useState<Reaction[]>(start?.reactions ?? [])
  const [count, setCount] = useState(start?.comments ?? 0)
  const [talk, setTalk] = useState<Pick<Talk, 'diary_name' | 'guests' | 'comments' | 'has_earlier' | 'can_tag' | 'gif_key'> | null>(null)
  const [open, setOpen] = useState(alwaysOpen)
  const [picking, setPicking] = useState(false)
  const [gif, setGif] = useState<Gif | null>(null)
  const [findingGif, setFindingGif] = useState(false)
  const [gifOnItsWay, setGifOnItsWay] = useState(false) // tapped: Send would leave it behind
  // Sent from here, by comment: this browser has them already, so they show at once.
  const [sentGifs, setSentGifs] = useState<Record<string, Gif>>({})
  // Hidden here, by comment: they stay so when the comments are closed and opened again.
  const [hiddenGifs, setHiddenGifs] = useState<Record<string, boolean>>({})
  // Together, so that a pick never outlives its name in the text: it may open the entry to them.
  const [{ text, picks }, setDraft] = useState<{ text: string; picks: Mentionable[] }>({ text: '', picks: [] })
  // Who can see the entry changed: whom to offer is asked again.
  const [offers, setOffers] = useState(0)
  // eslint-disable-next-line react-hooks/exhaustive-deps -- a change in the others makes it another function
  const people = useCallback(() => api.talk.mentionable(entryId), [entryId, offers, justUs, tagged])
  // Named in a comment just deleted: only the "With" line closes the entry to them (Andrew).
  const [left, setLeft] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  // About a reaction or the name: shown by the buttons, not below every comment.
  const [topError, setTopError] = useState<string | null>(null)
  const [loadFailed, setLoadFailed] = useState(false)
  // What to do again once the family knows what to call them.
  const [afterName, setAfterName] = useState<{ react: ReactionKind } | 'send' | null>(null)
  // State alone lets a double tap through: it is only set on the next render.
  const working = useRef(false)
  const reactButton = useRef<HTMLButtonElement>(null)
  const picker = useRef<HTMLDivElement>(null)
  const gifButton = useRef<HTMLButtonElement>(null)

  const mine = reactions.find((r) => r.mine)?.kind ?? null
  const chosen = REACTIONS.find((r) => r.kind === mine)
  const summary = reactionSummary(reactions)
  const guests = talk?.guests ?? []
  const stay = left.filter((name) => guests.includes(name))
  const opening = picks.filter((p) => p.opens)
  const tooLong = text.trim().length - MAX_CHARS
  const tooMuch =
    tooLong > 0 ? `A comment can be up to 2,000 characters long. Take out ${tooLong}.`
    : picks.length > MAX_MENTIONS ? `A comment can mention up to ${MAX_MENTIONS} people. Take out a name.`
    : null
  const canSend = (text.trim() !== '' || gif !== null) && !gifOnItsWay && tooMuch === null

  /** One thing at a time: what the server answers then matches what is on screen. */
  async function whileBusy(work: () => Promise<void>) {
    if (working.current) return
    working.current = true
    setBusy(true)
    setError(null)
    setTopError(null)
    try {
      await work()
    } finally {
      working.current = false
      setBusy(false)
    }
  }

  const load = useCallback(async () => {
    setLoadFailed(false)
    try {
      const all = await api.talk.get(entryId)
      setTalk(all)
      setReactions(all.reactions)
      if (!all.has_earlier) setCount(all.comments.length)
      // The diary's owner, on the entry's own page: no longer new. If it fails, the marks stay.
      if (alwaysOpen && all.as_of) api.talk.seen(entryId, all.as_of).catch(() => {})
    } catch {
      setLoadFailed(true)
    }
  }, [entryId, alwaysOpen])

  useEffect(() => {
    if (alwaysOpen) void Promise.resolve().then(load)
  }, [alwaysOpen, load, tagged])

  // Opened from a notice: the comments arrive after the browser has already looked for #comments.
  const ready = alwaysOpen && talk !== null
  useEffect(() => {
    if (ready && window.location.hash === '#comments') document.getElementById('comments')?.scrollIntoView()
  }, [ready])

  useEffect(() => {
    if (!alwaysOpen) return
    return onShowComments(entryId, () => {
      void load().then(() => document.getElementById('comments')?.scrollIntoView())
    })
  }, [alwaysOpen, entryId, load])

  // A tap anywhere else closes the choices. Not on pointerdown, which also starts a scroll;
  // and not at once: what is below moves up, and the tap would miss what it was meant for.
  useEffect(() => {
    if (!picking) return
    let timer: ReturnType<typeof setTimeout> | undefined
    function onTap(e: Event) {
      const at = e.target as Node
      if (picker.current?.contains(at) || reactButton.current?.contains(at)) return
      timer = setTimeout(() => setPicking(false), AFTER_TAP_MS)
    }
    document.addEventListener('pointerup', onTap)
    return () => {
      document.removeEventListener('pointerup', onTap)
      clearTimeout(timer)
    }
  }, [picking])

  function toggle() {
    if (!open) void load()
    setOpen(!open)
  }

  async function saveReaction(kind: ReactionKind) {
    const before = reactions
    const others = reactions.filter((r) => !r.mine)
    const takeBack = kind === mine
    setReactions(takeBack ? others : [...others, { kind, name: '', mine: true }])
    try {
      setReactions(takeBack ? await api.talk.unreact(entryId) : await api.talk.react(entryId, kind))
      setAfterName(null)
    } catch (e) {
      setReactions(before)
      if (needsName(e)) setAfterName({ react: kind })
      else setTopError('Your reaction was not saved. Try again.')
    }
  }

  function pick(kind: ReactionKind) {
    setPicking(false)
    reactButton.current?.focus()
    void whileBusy(() => saveReaction(kind))
  }

  async function sendComment() {
    // Whoever is picked from here on is for the next comment.
    setDraft((now) => ({ ...now, picks: [] }))
    const putBack = () => setDraft((now) => ({ ...now, picks: picksIn(now.text, [...picks, ...now.picks.filter((p) => !picks.some((x) => x.id === p.id))]) }))
    try {
      const body = text.trim()
      const comment = await (gif ? api.talk.comment(entryId, body, picks, gif.slug) : api.talk.comment(entryId, body, picks))
      if (gif) setSentGifs((sent) => ({ ...sent, [comment.id]: gif }))
      setTalk((t) => t && { ...t, comments: [...t.comments, comment] })
      setCount((n) => n + 1)
      // Whatever was typed or picked while it was on its way stays.
      setGif((now) => (now === gif ? null : now))
      setDraft((now) => {
        const rest = now.text.startsWith(text) ? now.text.slice(text.length).trimStart() : now.text
        return { text: rest, picks: picksIn(rest, now.picks) }
      })
      setAfterName(null)
      if (opening.length > 0) {
        setOffers((n) => n + 1)
        showEntry(entryId) // its "With" line
        void load() // who else sees the comments
      }
    } catch (e) {
      const changed = e instanceof ApiError && e.code === 'mentions_changed'
      if (!changed) putBack()
      if (needsName(e)) {
        setAfterName('send')
        return
      }
      setError(sendProblem(e))
      if (changed) setOffers((n) => n + 1)
    }
  }

  function closeGifs() {
    setFindingGif(false)
    gifButton.current?.focus()
  }

  function saveName(name: string) {
    void whileBusy(async () => {
      try {
        await api.auth.updateProfile({ display_name: name })
      } catch {
        setTopError('Your name was not saved. Try again.')
        return
      }
      // Best effort: the name is saved either way.
      void refreshUser().catch(() => undefined)
      if (afterName === 'send' && canSend) await sendComment()
      else if (afterName === 'send') setAfterName(null) // taken back meanwhile
      else if (afterName) await saveReaction(afterName.react)
    })
  }

  function remove(comment: TalkComment) {
    const staying = talk?.can_tag && !justUs ? guests.filter((name) => comment.mentions?.includes(name)) : []
    const warning = staying.length > 0 ? ` ${stillTagged(staying)}` : ''
    if (!confirm(`Delete this comment? This cannot be undone.${warning}`)) return
    void whileBusy(async () => {
      try {
        await api.talk.deleteComment(entryId, comment.id)
      } catch (e) {
        // Already gone counts as deleted.
        if (!(e instanceof ApiError && e.status === 404)) {
          setError('The comment was not deleted. Try again.')
          return
        }
      }
      setTalk((t) => t && { ...t, comments: t.comments.filter((c) => c.id !== comment.id) })
      setCount((n) => Math.max(0, n - 1))
      setLeft(staying)
    })
  }

  function showEarlier(shown: TalkComment[]) {
    void whileBusy(async () => {
      // The server can't look before a comment that is gone, so ask from the next one; when
      // none is left, from the newest.
      const gone = new Set<string>()
      for (;;) {
        const oldest = shown[gone.size]?.id
        try {
          const earlier = await api.talk.get(entryId, oldest)
          setTalk((t) => t && {
            ...t,
            comments: [...earlier.comments, ...t.comments.filter((c) => !gone.has(c.id))],
            has_earlier: earlier.has_earlier,
          })
          setCount((n) => Math.max(0, n - gone.size))
          return
        } catch (e) {
          if (oldest === undefined || !isGone(e)) {
            setError('Earlier comments could not be loaded. Try again.')
            return
          }
          gone.add(oldest)
        }
      }
    })
  }

  return (
    <div className="talk">
      {summary && <p className="talk-summary">{summary}</p>}
      <div className="talk-actions">
        <button
          ref={reactButton}
          type="button"
          className={`talk-action${chosen ? ' chosen' : ''}`}
          aria-expanded={picking}
          // Not `disabled`, which would drop the focus that pick() puts here.
          aria-disabled={busy}
          onClick={() => {
            if (!busy) setPicking(!picking)
          }}
        >
          {chosen ? `${chosen.emoji} ${chosen.label}` : 'React'}
        </button>
        {!alwaysOpen && (
          <button type="button" className="talk-action" aria-expanded={open} onClick={toggle}>
            {`💬 ${count > 0 ? plural(count, 'comment') : 'Comment'}`}
          </button>
        )}
      </div>
      {picking && (
        <div
          ref={picker}
          role="group"
          aria-label="Reactions"
          className="talk-picker"
          onKeyDown={(e) => {
            if (e.key !== 'Escape') return
            setPicking(false)
            reactButton.current?.focus()
          }}
        >
          {REACTIONS.map(({ kind, emoji, label }) => (
            <button key={kind} type="button" aria-pressed={kind === mine} onClick={() => pick(kind)}>
              <span aria-hidden="true">{emoji}</span>
              <small>{label}</small>
            </button>
          ))}
        </div>
      )}
      {afterName && (
        <DisplayNameForm
          label="What should the family call you?"
          submitLabel="Save"
          busy={busy}
          autoFocus
          onSubmit={saveName}
          onCancel={() => setAfterName(null)}
        />
      )}
      {topError && <p className="error-message" role="alert">{topError}</p>}
      {open && (
        <div className="talk-comments">
          {alwaysOpen && <h2>Comments</h2>}
          {!talk && !loadFailed && <p className="talk-note">Loading…</p>}
          {loadFailed && (
            <p className="error-message" role="alert">
              Comments could not be loaded.{' '}
              <button type="button" className="talk-link" onClick={load}>Try again</button>
            </p>
          )}
          {talk && (
            <>
              {talk.has_earlier && (
                <button type="button" className="talk-link" disabled={busy} onClick={() => showEarlier(talk.comments)}>
                  Show earlier comments
                </button>
              )}
              {talk.comments.length > 0 && (
                <ul>
                  {talk.comments.map((c) => (
                    <li key={c.id}>
                      <PersonAvatar person={c.author} size={28} />
                      <div>
                        <div className="talk-bubble">
                          <strong>{c.author.name}</strong>
                          {c.body && <p className="talk-body"><NamedText text={c.body} names={c.mentions ?? []} /></p>}
                          {c.gif_slug && (
                            <GifComment
                              gifKey={talk.gif_key}
                              slug={c.gif_slug}
                              start={sentGifs[c.id]}
                              byItself={gifsByThemselves}
                              hidden={hiddenGifs[c.id] ?? false}
                              onHide={(hidden) => setHiddenGifs((all) => ({ ...all, [c.id]: hidden }))}
                            />
                          )}
                        </div>
                        <small>
                          {timeAgo(c.created_at, new Date())}
                          {c.can_delete && (
                            <button type="button" className="talk-link" disabled={busy} onClick={() => remove(c)}>
                              Delete
                            </button>
                          )}
                        </small>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
              {stay.length > 0 && (
                <p className="talk-note" role="status">
                  <span>{stillTagged(stay)}</span>{' '}
                  {alwaysOpen
                    ? <button type="button" className="talk-link" onClick={() => showTags(entryId)}>Change who is tagged</button>
                    : <Link href={`/entries/${entryId}#tags`}>Change who is tagged</Link>}
                </p>
              )}
              {talk.gif_key && talk.comments.some((c) => c.gif_slug) && (
                <p className="talk-note">
                  {gifsByThemselves
                    ? <>GIFs come from KLIPY, which sees your internet address. You can turn them off in <Link href="/profile#gifs">Profile</Link>.</>
                    : 'GIFs come from KLIPY, which sees your internet address when you tap Show GIF.'}
                </p>
              )}
              {findingGif && talk.gif_key && (
                <GifPicker
                  gifKey={talk.gif_key}
                  onPicking={setGifOnItsWay}
                  onPick={(picked) => {
                    setGif(picked)
                    closeGifs()
                  }}
                  onClose={closeGifs}
                />
              )}
              {gif && (
                <div className="gif-comment">
                  {/* eslint-disable-next-line @next/next/no-img-element -- KLIPY's rules: straight from it, never through us */}
                  <img src={gif.url} alt={gif.title} width={gif.width} height={gif.height} referrerPolicy="no-referrer" />
                  <button type="button" className="talk-action" disabled={busy} onClick={() => setGif(null)}>Remove GIF</button>
                </div>
              )}
              <form
                onSubmit={(e) => {
                  e.preventDefault()
                  if (canSend) void whileBusy(sendComment)
                }}
              >
                <MentionBox
                  label="Mention somebody"
                  people={people}
                  onPick={(p) => setDraft((now) => ({ ...now, picks: [...now.picks.filter((x) => x.id !== p.id), p] }))}
                  aria-label="Write a comment"
                  placeholder="Write a comment…"
                  rows={2}
                  maxLength={MAX_CHARS}
                  value={text}
                  onChange={(next) => setDraft((now) => ({ text: next, picks: picksIn(next, now.picks) }))}
                />
                {talk.gif_key && (
                  <button
                    ref={gifButton}
                    type="button"
                    className="btn btn-secondary"
                    aria-expanded={findingGif}
                    onClick={() => setFindingGif(!findingGif)}
                  >
                    GIF
                  </button>
                )}
                <button type="submit" className="btn btn-primary" disabled={busy || !canSend}>Send</button>
              </form>
              {tooMuch && <p className="error-message" role="alert">{tooMuch}</p>}
              {opening.length > 0 && (
                <p className="talk-note" role="status">
                  {listNames(opening.map((p) => p.name))} will be tagged, and can open this entry with its photos and comments.
                </p>
              )}
              <p className="talk-note">
                {justUs
                  ? 'Only people who can edit this diary can see comments here. If the entry is shared with everyone, its comments are too.'
                  : `Everyone in ${talk.diary_name ?? 'the diary this is from'} can see comments and who wrote them.`}
                {!justUs && guests.length > 0 &&
                  ` ${whoIsTagged(guests)}, ${guests.length === 1 ? 'sees' : 'see'} the comments too.`}
              </p>
            </>
          )}
        </div>
      )}
      {error && <p className="error-message" role="alert">{error}</p>}
    </div>
  )
}

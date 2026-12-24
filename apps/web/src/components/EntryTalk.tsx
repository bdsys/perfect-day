'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import DisplayNameForm from '@/components/DisplayNameForm'
import { PersonAvatar } from '@/components/PersonAvatar'
import { api, ApiError, type Reaction, type ReactionKind, type Talk, type TalkComment } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { onShowComments, plural, REACTIONS, reactionSummary, timeAgo } from '@/lib/talk'

const MAX_CHARS = 2000

interface Props {
  entryId: string
  /** What the Feed already knows; the comments load when they are opened. */
  start?: { reactions: Reaction[]; comments: number }
  /** The entry's own page: loads itself and can't be closed. */
  alwaysOpen?: boolean
  /** Only the diary's owner and editors see this entry. */
  justUs?: boolean
}

const needsName = (e: unknown) => e instanceof ApiError && e.code === 'display_name_required'

function sendProblem(e: unknown): string {
  const status = e instanceof ApiError ? e.status : null
  if (status === 429) return 'That was a lot of comments. Wait a minute, then send it again.'
  if (status === 404) return 'This entry is no longer shared, so your comment was not sent.'
  return 'Your comment was not sent. Try again.'
}

/** Reactions and comments on one entry (row 122), for everyone who sees it. */
export function EntryTalk({ entryId, start, alwaysOpen = false, justUs = false }: Props) {
  const { refreshUser } = useAuth()
  const [reactions, setReactions] = useState<Reaction[]>(start?.reactions ?? [])
  const [count, setCount] = useState(start?.comments ?? 0)
  const [talk, setTalk] = useState<Pick<Talk, 'diary_name' | 'comments' | 'has_earlier'> | null>(null)
  const [open, setOpen] = useState(alwaysOpen)
  const [picking, setPicking] = useState(false)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [loadFailed, setLoadFailed] = useState(false)
  // What to do again once the family knows what to call them.
  const [afterName, setAfterName] = useState<{ react: ReactionKind } | 'send' | null>(null)
  // State alone lets a double tap through: it is only set on the next render.
  const working = useRef(false)
  const reactButton = useRef<HTMLButtonElement>(null)

  const mine = reactions.find((r) => r.mine)?.kind ?? null
  const chosen = REACTIONS.find((r) => r.kind === mine)
  const summary = reactionSummary(reactions)

  /** One thing at a time: what the server answers then matches what is on screen. */
  async function whileBusy(work: () => Promise<void>) {
    if (working.current) return
    working.current = true
    setBusy(true)
    setError(null)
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
    } catch {
      setLoadFailed(true)
    }
  }, [entryId])

  useEffect(() => {
    if (alwaysOpen) void Promise.resolve().then(load)
  }, [alwaysOpen, load])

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
      else setError('Your reaction was not saved. Try again.')
    }
  }

  function pick(kind: ReactionKind) {
    setPicking(false)
    reactButton.current?.focus()
    void whileBusy(() => saveReaction(kind))
  }

  async function sendComment() {
    try {
      const comment = await api.talk.comment(entryId, text.trim())
      setTalk((t) => t && { ...t, comments: [...t.comments, comment] })
      setCount((n) => n + 1)
      // Whatever was typed while it was on its way stays.
      setText((now) => (now.startsWith(text) ? now.slice(text.length).trimStart() : now))
      setAfterName(null)
    } catch (e) {
      if (needsName(e)) setAfterName('send')
      else setError(sendProblem(e))
    }
  }

  function saveName(name: string) {
    void whileBusy(async () => {
      try {
        await api.auth.updateProfile({ display_name: name })
      } catch {
        setError('Your name was not saved. Try again.')
        return
      }
      // Best effort: the name is saved either way.
      void refreshUser().catch(() => undefined)
      if (afterName === 'send') await sendComment()
      else if (afterName) await saveReaction(afterName.react)
    })
  }

  function remove(comment: TalkComment) {
    if (!confirm('Delete this comment? This cannot be undone.')) return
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
    })
  }

  function showEarlier(oldest: string) {
    void whileBusy(async () => {
      try {
        const earlier = await api.talk.get(entryId, oldest)
        setTalk((t) => t && { ...t, comments: [...earlier.comments, ...t.comments], has_earlier: earlier.has_earlier })
      } catch {
        setError('Earlier comments could not be loaded. Try again.')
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
          disabled={busy}
          onClick={() => setPicking(!picking)}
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
                <button type="button" className="talk-link" disabled={busy} onClick={() => showEarlier(talk.comments[0].id)}>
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
                          <p className="talk-body">{c.body}</p>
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
              <form
                onSubmit={(e) => {
                  e.preventDefault()
                  if (text.trim()) void whileBusy(sendComment)
                }}
              >
                <textarea
                  aria-label="Write a comment"
                  placeholder="Write a comment…"
                  rows={2}
                  maxLength={MAX_CHARS}
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                />
                <button type="submit" className="btn btn-primary" disabled={busy || !text.trim()}>Send</button>
              </form>
              <p className="talk-note">
                {justUs
                  ? 'Only people who can edit this diary can see comments here. If the entry is shared with everyone, its comments are too.'
                  : `Everyone in ${talk.diary_name} can see comments and who wrote them.`}
              </p>
            </>
          )}
        </div>
      )}
      {error && <p className="error-message" role="alert">{error}</p>}
    </div>
  )
}

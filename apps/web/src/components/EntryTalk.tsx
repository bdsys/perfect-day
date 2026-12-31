'use client'

import Link from 'next/link'
import { type ReactNode, useCallback, useEffect, useRef, useState } from 'react'
import { Comment } from '@/components/Comment'
import { canSend, CommentBox, EMPTY, type Draft } from '@/components/CommentBox'
import DisplayNameForm from '@/components/DisplayNameForm'
import { useReactionPicker } from '@/components/ReactionPicker'
import { api, ApiError, type Reaction, type ReactionKind, type Talk, type TalkComment } from '@/lib/api'
import { whoIsTagged } from '@/lib/audience'
import { useAuth } from '@/lib/auth-context'
import type { Gif } from '@/lib/klipy'
import { picksIn } from '@/lib/mention'
import { useShowGifs } from '@/lib/use-show-gifs'
import { tagProblem } from '@/lib/tags'
import { listNames, onShowComments, plural, reactionSummary, showEntry, showTags } from '@/lib/talk'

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

/** The box for a new comment; the others are named after the comment they reply to. */
const NEW = 'new'
/** Where a message goes: by the entry's own buttons, below everything, by one comment, or by
 *  the box under it. */
const by = (commentId: string) => `by ${commentId}`
const box = (commentId: string) => `box ${commentId}`

/** How many pages of earlier comments to look through for the one a notice is about. */
const MAX_PAGES = 10

type Shown = Pick<Talk, 'diary_name' | 'guests' | 'comments' | 'has_earlier' | 'earlier' | 'can_tag' | 'gif_key'>

/** Both together in the order written, `now` for the ones in both. */
function joined(before: TalkComment[], now: TalkComment[]): TalkComment[] {
  const known = new Set(now.map((c) => c.id))
  return [...before.filter((c) => !known.has(c.id)), ...now]
    .sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at))
}

/** What is shown, with an earlier page. */
function withEarlier<T extends Shown>(shown: T, page: Talk): T {
  return { ...shown, comments: joined(shown.comments, page.comments), has_earlier: page.has_earlier, earlier: page.earlier }
}

/** The comment a link to this page names, or "comments" for all of them. */
function linkedTo(): string | undefined {
  const { hash } = window.location
  return hash === '#comments' ? 'comments' : /^#comment-(.+)$/.exec(hash)?.[1]
}

function sendProblem(e: unknown): string {
  const status = e instanceof ApiError ? e.status : null
  if (e instanceof ApiError && e.code === 'mentions_changed') {
    return 'Who can see this entry has changed, so your comment was not sent. Type @ and pick the names again.'
  }
  if (e instanceof ApiError && e.code === 'comment_deleted') return 'That comment was deleted, so your reply was not sent.'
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
  const [talk, setTalk] = useState<Shown | null>(null)
  const [open, setOpen] = useState(alwaysOpen)
  // What is written in each box; it stays when another one is opened (row 166).
  const [drafts, setDrafts] = useState<Record<string, Draft>>({})
  const setDraft = useCallback((of: string, change: (now: Draft) => Draft) => {
    setDrafts((all) => ({ ...all, [of]: change(all[of] ?? EMPTY) }))
  }, [])
  /** The comment being answered. */
  const [replying, setReplying] = useState<string | null>(null)
  // Where a notice led. Each one is a new object, so the same place is gone to again.
  const [here, setHere] = useState<{ to: string } | null>(null)
  // Sent from here, by comment: this browser has them already, so they show at once.
  const [sentGifs, setSentGifs] = useState<Record<string, Gif>>({})
  // Hidden here, by comment: they stay so when the comments are closed and opened again.
  const [hiddenGifs, setHiddenGifs] = useState<Record<string, boolean>>({})
  // Who can see the entry changed: whom to offer is asked again.
  const [offers, setOffers] = useState(0)
  // eslint-disable-next-line react-hooks/exhaustive-deps -- a change in the others makes it another function
  const people = useCallback(() => api.talk.mentionable(entryId), [entryId, offers, justUs, tagged])
  // Named in a comment just deleted: only the "With" line closes the entry to them (Andrew).
  const [left, setLeft] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<{ at: string; text: string } | null>(null)
  const [loadFailed, setLoadFailed] = useState(false)
  // What to do again once the family knows what to call them.
  const [afterName, setAfterName] = useState<{ react: ReactionKind; to: string | null } | { send: string } | null>(null)
  // State alone lets a double tap through: it is only set on the next render.
  const working = useRef(false)

  const mine = reactions.find((r) => r.mine)?.kind ?? null
  const summary = reactionSummary(reactions)
  const guests = talk?.guests ?? []
  const stay = left.filter((name) => guests.includes(name))
  /** One thing at a time: what the server answers then matches what is on screen. */
  async function whileBusy(work: () => Promise<void>) {
    if (working.current) return
    working.current = true
    setBusy(true)
    setProblem(null)
    try {
      await work()
    } finally {
      working.current = false
      setBusy(false)
    }
  }

  // Where to go once the comments are there: kept while they don't load, for "Try again".
  const wanted = useRef<string | undefined>(undefined)
  /** `look`: the comment to go to afterwards, or "comments". */
  const load = useCallback(async (look: string | undefined = wanted.current) => {
    wanted.current = look
    setLoadFailed(false)
    try {
      let all = await api.talk.get(entryId)
      try {
        const missing = () => look && look !== 'comments' && !all.comments.some((c) => c.id === look)
        for (let page = 0; page < MAX_PAGES && all.has_earlier && all.earlier && missing(); page++) {
          all = withEarlier(all, await api.talk.get(entryId, all.earlier))
        }
      } catch {
        // The newest are there; "Show earlier comments" can be tried again.
      }
      setTalk(all)
      setReactions(all.reactions)
      if (!all.has_earlier) setCount(all.comments.length)
      if (look) setHere({ to: look })
      wanted.current = undefined
      // The diary's owner, on the entry's own page: no longer new. If it fails, the marks stay.
      if (alwaysOpen && all.as_of) api.talk.seen(entryId, all.as_of).catch(() => {})
    } catch {
      setLoadFailed(true)
      if (look) setHere({ to: 'comments' }) // where it says so
    }
  }, [entryId, alwaysOpen])

  // Opened from a notice: the comments arrive after the browser has already looked for the
  // place in the link. Only the first time, not when they load again.
  const arrived = useRef(false)
  useEffect(() => {
    if (!alwaysOpen) return
    void Promise.resolve().then(() => {
      const look = arrived.current ? undefined : linkedTo()
      arrived.current = true
      return load(look)
    })
  }, [alwaysOpen, load, tagged])

  useEffect(() => {
    if (!here) return
    const place = document.getElementById(`comment-${here.to}`) ?? document.getElementById('comments')
    place?.scrollIntoView()
  }, [here])

  useEffect(() => {
    if (!alwaysOpen) return
    return onShowComments(entryId, (commentId) => void load(commentId ?? 'comments'))
  }, [alwaysOpen, entryId, load])

  function toggle() {
    if (!open) void load()
    setOpen(!open)
  }

  /** To the entry, or to the comment `to`. */
  async function saveReaction(kind: ReactionKind, to: string | null) {
    const before = to ? talk?.comments.find((c) => c.id === to)?.reactions ?? [] : reactions
    const show = (now: Reaction[]) => {
      if (!to) setReactions(now)
      else setTalk((t) => t && { ...t, comments: t.comments.map((c) => (c.id === to ? { ...c, reactions: now } : c)) })
    }
    const takeBack = before.some((r) => r.mine && r.kind === kind)
    const others = before.filter((r) => !r.mine)
    show(takeBack ? others : [...others, { kind, name: '', mine: true }])
    try {
      if (to) show(await (takeBack ? api.talk.unreactToComment(entryId, to) : api.talk.reactToComment(entryId, to, kind)))
      else show(await (takeBack ? api.talk.unreact(entryId) : api.talk.react(entryId, kind)))
      setAfterName(null)
    } catch (e) {
      show(before)
      if (needsName(e)) setAfterName({ react: kind, to })
      else setProblem({ at: to ? by(to) : 'top', text: 'Your reaction was not saved. Try again.' })
    }
  }

  /** What is written in the box `of`: NEW, or the comment it answers. */
  async function sendComment(of: string) {
    const { text, picks, gif } = drafts[of] ?? EMPTY
    const replyTo = of === NEW ? undefined : of
    // Whoever is picked from here on is for the next comment.
    setDraft(of, (now) => ({ ...now, picks: [] }))
    const putBack = () => setDraft(of, (now) => ({ ...now, picks: picksIn(now.text, [...picks, ...now.picks.filter((p) => !picks.some((x) => x.id === p.id))]) }))
    try {
      const body = text.trim()
      const rest: [string?, string?] = replyTo ? [gif?.slug, replyTo] : gif ? [gif.slug] : []
      const comment = await api.talk.comment(entryId, body, picks, ...rest)
      if (gif) setSentGifs((sent) => ({ ...sent, [comment.id]: gif }))
      setTalk((t) => t && { ...t, comments: [...t.comments, comment] })
      setCount((n) => n + 1)
      // Whatever was typed or picked while it was on its way stays.
      const left = (now: Draft): Draft => {
        const more = now.text.startsWith(text) ? now.text.slice(text.length).trimStart() : now.text
        return { ...now, text: more, picks: picksIn(more, now.picks), gif: now.gif === gif ? null : now.gif }
      }
      setDraft(of, left)
      setAfterName(null)
      if (replyTo) setReplying((now) => (now === replyTo ? null : now))
      if (picks.some((p) => p.opens)) {
        setOffers((n) => n + 1)
        showEntry(entryId) // its "With" line
        void load() // who else sees the comments
      }
    } catch (e) {
      const changed = e instanceof ApiError && e.code === 'mentions_changed'
      if (!changed) putBack()
      if (needsName(e)) {
        setAfterName({ send: of })
        return
      }
      setProblem({ at: replyTo ? box(replyTo) : 'end', text: sendProblem(e) })
      if (changed) setOffers((n) => n + 1)
    }
  }

  // The question what to call them stands where they were: by the entry's buttons, a comment or
  // the box under one.
  const nameAt = !afterName ? null
    : 'react' in afterName ? (afterName.to ? by(afterName.to) : 'top')
      : afterName.send === NEW ? 'top' : box(afterName.send)

  function saveName(name: string) {
    void whileBusy(async () => {
      try {
        await api.auth.updateProfile({ display_name: name })
      } catch {
        setProblem({ at: nameAt ?? 'top', text: 'Your name was not saved. Try again.' })
        return
      }
      // Best effort: the name is saved either way.
      void refreshUser().catch(() => undefined)
      if (!afterName) return
      if ('react' in afterName) await saveReaction(afterName.react, afterName.to)
      else if (canSend(drafts[afterName.send] ?? EMPTY)) await sendComment(afterName.send)
      else setAfterName(null) // taken back meanwhile
    })
  }

  function remove(comment: TalkComment) {
    const replies = talk?.comments.filter((c) => c.reply_to === comment.id) ?? []
    const going = [comment, ...replies]
    const staying = talk?.can_tag && !justUs ? guests.filter((name) => going.some((c) => c.mentions?.includes(name))) : []
    const warning = staying.length > 0 ? ` ${stillTagged(staying)}` : ''
    const what = comment.reply_to ? 'reply' : 'comment'
    const along = replies.length === 0 ? '' : ` and its ${replies.length === 1 ? 'reply' : `${replies.length} replies`}`
    if (!confirm(`Delete this ${what}${along}? This cannot be undone.${warning}`)) return
    void whileBusy(async () => {
      try {
        await api.talk.deleteComment(entryId, comment.id)
      } catch (e) {
        // Already gone counts as deleted.
        if (!(e instanceof ApiError && e.status === 404)) {
          setProblem({ at: by(comment.id), text: `The ${what} was not deleted. Try again.` })
          return
        }
      }
      setTalk((t) => t && { ...t, comments: t.comments.filter((c) => c.id !== comment.id && c.reply_to !== comment.id) })
      setCount((n) => Math.max(0, n - going.length))
      setLeft(staying)
    })
  }

  function showEarlier() {
    void whileBusy(async () => {
      try {
        const page = await api.talk.get(entryId, talk?.earlier ?? undefined)
        // A comment answered since this page loaded is among the newest now, not in the page.
        const { comments } = await api.talk.get(entryId)
        setTalk((t) => t && { ...withEarlier(t, page), comments: joined(withEarlier(t, page).comments, comments) })
      } catch {
        setProblem({ at: 'end', text: 'Earlier comments could not be loaded. Try again.' })
      }
    })
  }

  const react = useReactionPicker({ mine, busy, onPick: (kind) => void whileBusy(() => saveReaction(kind, null)) })

  /** What belongs in one place: the question what to call them, and what went wrong. */
  const noteAt = (at: string) => (
    <>
      {nameAt === at && (
        <DisplayNameForm
          label="What should the family call you?"
          submitLabel="Save"
          busy={busy}
          autoFocus
          onSubmit={saveName}
          onCancel={() => setAfterName(null)}
        />
      )}
      {problem?.at === at && <p className="error-message" role="alert">{problem.text}</p>}
    </>
  )

  const comment = (c: TalkComment, of: Shown, children?: ReactNode) => (
    <Comment
      key={c.id}
      comment={c}
      busy={busy}
      here={here?.to === c.id}
      gif={{
        gifKey: of.gif_key,
        start: sentGifs[c.id],
        byItself: gifsByThemselves,
        hidden: hiddenGifs[c.id] ?? false,
        onHide: (hidden) => setHiddenGifs((all) => ({ ...all, [c.id]: hidden })),
      }}
      onReact={(kind) => void whileBusy(() => saveReaction(kind, c.id))}
      onDelete={() => remove(c)}
      reply={c.reply_to ? undefined : { open: replying === c.id, onToggle: () => setReplying(replying === c.id ? null : c.id) }}
      note={noteAt(by(c.id))}
    >
      {children}
    </Comment>
  )

  const write = (at: string, of: Shown, label: string, placeholder: string) => (
    <CommentBox
      draft={drafts[at] ?? EMPTY}
      onDraft={setDraft}
      box={at}
      people={people}
      gifKey={of.gif_key}
      busy={busy}
      onSend={() => void whileBusy(() => sendComment(at))}
      label={label}
      placeholder={placeholder}
      autoFocus={at !== NEW}
    />
  )

  /** A comment, its replies in the order written, and the box to answer it. */
  const thread = (c: TalkComment, of: Shown) => {
    const { name } = c.author
    const replies = of.comments.filter((x) => x.reply_to === c.id)
    return comment(c, of, (
      <>
        {replies.length > 0 && <ul aria-label={`Replies to ${name}`}>{replies.map((x) => comment(x, of))}</ul>}
        {replying === c.id && write(c.id, of, `Reply to ${name}`, `Reply to ${name}…`)}
        {noteAt(box(c.id))}
      </>
    ))
  }

  return (
    <div className="talk">
      {summary && <p className="talk-summary">{summary}</p>}
      <div className="talk-actions">
        {react.button}
        {!alwaysOpen && (
          <button type="button" className="talk-action" aria-expanded={open} onClick={toggle}>
            {`💬 ${count > 0 ? plural(count, 'comment') : 'Comment'}`}
          </button>
        )}
      </div>
      {react.choices}
      {noteAt('top')}
      {open && (
        <div className="talk-comments">
          {alwaysOpen && <h2>Comments</h2>}
          {!talk && !loadFailed && <p className="talk-note">Loading…</p>}
          {loadFailed && (
            <p className="error-message" role="alert">
              Comments could not be loaded.{' '}
              <button type="button" className="talk-link" onClick={() => void load()}>Try again</button>
            </p>
          )}
          {talk && (
            <>
              {talk.has_earlier && (
                <button type="button" className="talk-link" disabled={busy} onClick={showEarlier}>
                  Show earlier comments
                </button>
              )}
              {talk.comments.length > 0 && (
                <ul>{talk.comments.filter((c) => !c.reply_to).map((c) => thread(c, talk))}</ul>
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
              {write(NEW, talk, 'Write a comment', 'Write a comment…')}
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
      {noteAt('end')}
    </div>
  )
}

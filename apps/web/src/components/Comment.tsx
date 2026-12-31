'use client'

import { type ReactNode, useEffect, useRef } from 'react'
import { GifComment } from '@/components/GifComment'
import { NamedText } from '@/components/NamedText'
import { PersonAvatar } from '@/components/PersonAvatar'
import { useReactionPicker } from '@/components/ReactionPicker'
import type { ReactionKind, TalkComment } from '@/lib/api'
import type { Gif } from '@/lib/klipy'
import { reactionSummary, timeAgo } from '@/lib/talk'

interface Props {
  comment: TalkComment
  busy: boolean
  /** A notice led to this one. */
  here: boolean
  gif: { gifKey: string | null; start?: Gif; byItself: boolean; hidden: boolean; onHide: (hidden: boolean) => void }
  onReact: (kind: ReactionKind) => void
  onDelete: () => void
  /** Only a comment can be answered, not a reply. */
  reply?: { open: boolean; onToggle: () => void }
  /** About this one: what went wrong, or the question what to call them. */
  note?: ReactNode
  /** Its replies, and the box for another. */
  children?: ReactNode
}

/** One comment (row 122), or one reply to a comment (row 166). */
export function Comment({ comment: c, busy, here, gif, onReact, onDelete, reply, note, children }: Props) {
  const name = c.author.name
  const reactions = c.reactions ?? []
  const summary = reactionSummary(reactions)
  const react = useReactionPicker({
    mine: reactions.find((r) => r.mine)?.kind ?? null,
    busy,
    onPick: onReact,
    to: `${name}’s ${c.reply_to ? 'reply' : 'comment'}`,
  })

  // The box went away with the focus in it: back to the button that opened it.
  const replyButton = useRef<HTMLButtonElement>(null)
  const wasOpen = useRef(false)
  const replying = reply?.open ?? false
  useEffect(() => {
    if (wasOpen.current && !replying && document.activeElement === document.body) replyButton.current?.focus()
    wasOpen.current = replying
  }, [replying])

  return (
    <li id={`comment-${c.id}`} className={here ? 'talk-here' : undefined}>
      <PersonAvatar person={c.author} size={28} />
      <div>
        <div className="talk-said">
          <div className="talk-bubble">
            <strong>{name}</strong>
            {c.body && <p className="talk-body"><NamedText text={c.body} names={c.mentions ?? []} /></p>}
            {c.gif_slug && <GifComment slug={c.gif_slug} {...gif} />}
          </div>
          {summary && <p className="talk-summary">{summary}</p>}
          <small>
            {timeAgo(c.created_at, new Date())}
            {react.button}
            {reply && (
              <button
                ref={replyButton}
                type="button"
                className="talk-action"
                aria-label={`Reply to ${name}`}
                aria-expanded={reply.open}
                onClick={reply.onToggle}
              >
                Reply
              </button>
            )}
            {c.can_delete && (
              <button type="button" className="talk-link" disabled={busy} onClick={onDelete}>
                Delete
              </button>
            )}
          </small>
          {react.choices}
          {note}
        </div>
        {children}
      </div>
    </li>
  )
}

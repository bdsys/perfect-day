'use client'

import { useCallback, useRef, useState } from 'react'
import { GifPicker } from '@/components/GifPicker'
import { MentionBox } from '@/components/MentionBox'
import { useEmojiButton } from '@/components/useEmojiButton'
import type { Mentionable } from '@/lib/api'
import type { Gif } from '@/lib/klipy'
import { picksIn } from '@/lib/mention'
import { listNames } from '@/lib/talk'

const MAX_CHARS = 2000
const MAX_MENTIONS = 10

/** What is being written in one box. The text and the picks together, so that a pick never
 *  outlives its name in the text: it may open the entry to them. */
export interface Draft {
  text: string
  picks: Mentionable[]
  gif: Gif | null
  /** A GIF was tapped and is on its way: Send would leave it behind. */
  gifComing: boolean
}

export const EMPTY: Draft = { text: '', picks: [], gif: null, gifComing: false }

function tooMuch({ text, picks }: Draft): string | null {
  const over = text.trim().length - MAX_CHARS
  if (over > 0) return `A comment can be up to 2,000 characters long. Take out ${over}.`
  return picks.length > MAX_MENTIONS ? `A comment can mention up to ${MAX_MENTIONS} people. Take out a name.` : null
}

export const canSend = (draft: Draft) =>
  (draft.text.trim() !== '' || draft.gif !== null) && !draft.gifComing && tooMuch(draft) === null

interface Props {
  draft: Draft
  /** Has to stay the same function: GifPicker cleans up whenever it is given another. */
  onDraft: (box: string, change: (now: Draft) => Draft) => void
  /** Which box this is, for `onDraft`. */
  box: string
  /** Whom to offer after an "@". */
  people: () => Promise<Mentionable[]>
  gifKey: string | null
  busy: boolean
  onSend: () => void
  label: string
  placeholder: string
  autoFocus?: boolean
}

/** Where a comment (row 122) or a reply to one (row 166) is written, with @ names and a GIF. */
export function CommentBox({ draft, onDraft: change, box, people, gifKey, busy, onSend, label, placeholder, autoFocus }: Props) {
  const [findingGif, setFindingGif] = useState(false)
  const gifButton = useRef<HTMLButtonElement>(null)
  const { text, picks, gif } = draft
  const problem = tooMuch(draft)
  const opening = picks.filter((p) => p.opens)
  const onDraft = useCallback((to: (now: Draft) => Draft) => change(box, to), [change, box])
  const onPicking = useCallback((gifComing: boolean) => onDraft((now) => ({ ...now, gifComing })), [onDraft])

  const write = (next: string) => onDraft((now) => ({ ...now, text: next, picks: picksIn(next, now.picks) }))
  const textBox = useRef<HTMLTextAreaElement>(null)
  const emoji = useEmojiButton(textBox, text, write, { onOpen: () => setFindingGif(false) }) // one list at a time

  function closeGifs() {
    setFindingGif(false)
    gifButton.current?.focus()
  }

  return (
    <>
      {emoji.list}
      {findingGif && gifKey && (
        <GifPicker
          gifKey={gifKey}
          onPicking={onPicking}
          onPick={(picked) => {
            onDraft((now) => ({ ...now, gif: picked }))
            closeGifs()
          }}
          onClose={closeGifs}
        />
      )}
      {gif && (
        <div className="gif-comment">
          {/* eslint-disable-next-line @next/next/no-img-element -- KLIPY's rules: straight from it, never through us */}
          <img src={gif.url} alt={gif.title} width={gif.width} height={gif.height} referrerPolicy="no-referrer" />
          <button type="button" className="talk-action" disabled={busy} onClick={() => onDraft((now) => ({ ...now, gif: null }))}>
            Remove GIF
          </button>
        </div>
      )}
      <form
        className="comment-form"
        onSubmit={(e) => {
          e.preventDefault()
          if (canSend(draft)) onSend()
        }}
      >
        <MentionBox
          label="Mention somebody"
          people={people}
          onPick={(p) => onDraft((now) => ({ ...now, picks: [...now.picks.filter((x) => x.id !== p.id), p] }))}
          aria-label={label}
          placeholder={placeholder}
          rows={2}
          maxLength={MAX_CHARS}
          autoFocus={autoFocus}
          value={text}
          onChange={write}
          boxRef={textBox}
        />
        {emoji.button}
        {gifKey && (
          <button
            ref={gifButton}
            type="button"
            className="btn btn-secondary"
            aria-expanded={findingGif}
            onClick={() => {
              emoji.close()
              setFindingGif(!findingGif)
            }}
          >
            GIF
          </button>
        )}
        <button type="submit" className="btn btn-primary" disabled={busy || !canSend(draft)}>Send</button>
      </form>
      {problem && <p className="error-message" role="alert">{problem}</p>}
      {opening.length > 0 && (
        <p className="talk-note" role="status">
          {listNames(opening.map((p) => p.name))} will be tagged, and can open this entry with its photos and comments.
        </p>
      )}
    </>
  )
}

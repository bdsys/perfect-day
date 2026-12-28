'use client'

import { useLayoutEffect, useRef, useState, type KeyboardEvent, type SyntheticEvent, type TextareaHTMLAttributes } from 'react'
import { api, type Person } from '@/lib/api'
import { insertName, matching, mentionAt } from '@/lib/mention'

interface Props extends Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, 'value' | 'onChange'> {
  entryId: string
  value: string
  onChange: (text: string) => void
  onPick: (person: Person) => void
}

/** A text box where "@ka" offers your friends (row 148). Picking one writes their name. Enter in
 *  the text never picks: a tag opens the entry to somebody, so it takes a deliberate choice. */
export function MentionBox({ entryId, value, onChange, onPick, ...rest }: Props) {
  const box = useRef<HTMLTextAreaElement>(null)
  const list = useRef<HTMLDivElement>(null)
  const [caret, setCaret] = useState(0)
  const [friends, setFriends] = useState<Person[]>([])
  const asked = useRef(false)
  const [closedAt, setClosedAt] = useState<number | null>(null) // the "@" that Escape was pressed for
  const goTo = useRef<number | null>(null)

  const mention = mentionAt(value, caret)
  const found = mention && mention.start !== closedAt ? matching(friends, mention.query) : []

  // Once the text with the name in it is on screen.
  useLayoutEffect(() => {
    if (goTo.current === null) return
    box.current?.focus()
    box.current?.setSelectionRange(goTo.current, goTo.current)
    goTo.current = null
  }, [value])

  function moved(e: SyntheticEvent<HTMLTextAreaElement>) {
    const { value: text, selectionStart } = e.currentTarget
    setCaret(selectionStart)
    if (!mentionAt(text, selectionStart)) {
      setClosedAt(null) // the next "@" is a new one, wherever it is
      return
    }
    if (asked.current) return
    asked.current = true
    api.entries.taggable(entryId).then(setFriends, () => { asked.current = false })
  }

  function pick(person: Person) {
    if (!mention) return
    const next = insertName(value, mention.start, caret, person.name)
    goTo.current = next.caret
    setCaret(next.caret)
    onChange(next.text)
    onPick(person)
  }

  function onKeyDown(e: KeyboardEvent) {
    if (found.length === 0) return
    if (e.key === 'Escape') {
      e.preventDefault()
      setClosedAt(mention!.start)
      box.current?.focus()
      return
    }
    const step = e.key === 'ArrowDown' ? 1 : e.key === 'ArrowUp' ? -1 : 0
    const buttons = [...(list.current?.querySelectorAll('button') ?? [])]
    const at = buttons.indexOf(document.activeElement as HTMLButtonElement)
    if (step === 0 || (at === -1 && step === -1)) return
    e.preventDefault()
    const next = at + step
    if (next < 0) box.current?.focus()
    else buttons[Math.min(next, buttons.length - 1)].focus()
  }

  return (
    <div onKeyDown={onKeyDown}>
      {/* Before the text, so it can stay in view beside it: on a phone, the keyboard covers what is
          below a long text. */}
      {found.length > 0 && (
        <div className="mention-place">
          <div ref={list} role="group" aria-label="Tag a friend" className="friend-picks mention-picks">
            {found.map((p) => (
              <button key={p.id} type="button" className="btn btn-secondary" onClick={() => pick(p)}>{p.name}</button>
            ))}
          </div>
        </div>
      )}
      <textarea
        {...rest}
        ref={box}
        value={value}
        onChange={(e) => {
          moved(e)
          onChange(e.target.value)
        }}
        onSelect={moved}
      />
      <p role="status" className="visually-hidden">
        {found.length > 0 && 'There are friends you can tag. Press the down arrow to reach them.'}
      </p>
    </div>
  )
}

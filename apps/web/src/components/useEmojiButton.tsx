'use client'

import { useEffect, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from 'react'
import { Smile } from 'lucide-react'
import { EmojiPanel } from '@/components/EmojiPanel'
import { insertText } from '@/lib/insertText'

/** A button that puts an emoji where the cursor is in `box` (row 168), and the list it opens, for
 *  the caller to place. Not shown where a finger is the only pointer: see .emoji-button. */
export function useEmojiButton(
  box: RefObject<HTMLInputElement | HTMLTextAreaElement | null>,
  value: string,
  onChange: (text: string) => void,
  { label = 'Add an emoji', onOpen }: { label?: string; onOpen?: () => void } = {},
): { button: ReactNode; list: ReactNode; close: () => void } {
  const [open, setOpen] = useState(false)
  const button = useRef<HTMLButtonElement>(null)
  const goTo = useRef<number | null>(null)
  // A box nobody has been in says its cursor is at the start; the emoji belongs at the end.
  const beenIn = useRef(false)

  useEffect(() => {
    const el = box.current
    if (!el) return
    const entered = () => { beenIn.current = true }
    if (document.activeElement === el) entered()
    el.addEventListener('focus', entered)
    return () => el.removeEventListener('focus', entered)
  }, [box])

  // Once the text with the emoji in it is on screen. A pick always closes the list, and may leave
  // the text as it was: the same emoji over itself.
  useLayoutEffect(() => {
    if (goTo.current === null) return
    box.current?.focus()
    box.current?.setSelectionRange(goTo.current, goTo.current)
    goTo.current = null
  }, [box, value, open])

  function pick(emoji: string) {
    const el = box.current
    const end = value.length
    const next = insertText(value, beenIn.current ? (el?.selectionStart ?? end) : end, beenIn.current ? (el?.selectionEnd ?? end) : end, emoji)
    goTo.current = next.caret
    setOpen(false)
    onChange(next.text)
  }

  return {
    button: (
      <button
        ref={button}
        type="button"
        className="btn btn-secondary emoji-button"
        aria-label={label}
        title={label}
        aria-expanded={open}
        onClick={() => {
          if (!open) onOpen?.()
          setOpen(!open)
        }}
      >
        <Smile aria-hidden size={18} />
      </button>
    ),
    list: open && (
      <EmojiPanel
        onPick={pick}
        onClose={() => {
          setOpen(false)
          button.current?.focus()
        }}
      />
    ),
    close: () => setOpen(false),
  }
}

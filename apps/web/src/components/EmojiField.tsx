'use client'

import { useRef, type ReactNode, type RefObject } from 'react'
import { useEmojiButton } from '@/components/useEmojiButton'

interface Props<T extends HTMLInputElement | HTMLTextAreaElement> {
  /** The box's id, for its label. */
  id: string
  name: string
  value: string
  onChange: (text: string) => void
  /** What the emoji button says to a screen reader. */
  button: string
  children: (box: RefObject<T | null>) => ReactNode
}

/** A labelled box with an emoji button beside its label (row 168). */
export function EmojiField<T extends HTMLInputElement | HTMLTextAreaElement>({ id, name, value, onChange, button, children }: Props<T>) {
  const box = useRef<T>(null)
  const emoji = useEmojiButton(box, value, onChange, { label: button })
  return (
    <div className="form-field">
      <div className="emoji-field-top">
        <label className="form-label" htmlFor={id}>{name}</label>
        {emoji.button}
      </div>
      {emoji.list}
      {children(box)}
    </div>
  )
}

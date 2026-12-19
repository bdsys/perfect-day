'use client'

import { useState } from 'react'

export const DISPLAY_NAME_LABEL = 'Your name, as people with the link will see it'

interface Props {
  initial?: string
  submitLabel: string
  busy: boolean
  onSubmit: (name: string) => void
  onCancel?: () => void
  label?: string
  autoFocus?: boolean
}

/** Asks for the name other people see: on a wish list's link, or (with its own label) in a diary. */
export default function DisplayNameForm({
  initial = '',
  submitLabel,
  busy,
  onSubmit,
  onCancel,
  label = DISPLAY_NAME_LABEL,
  autoFocus = false,
}: Props) {
  const [name, setName] = useState(initial)
  return (
    <form
      onSubmit={(ev) => {
        ev.preventDefault()
        onSubmit(name.trim())
      }}
      style={{ marginBottom: '1rem' }}
    >
      <label>
        {label}
        <input
          type="text"
          required
          maxLength={100}
          autoFocus={autoFocus}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
      </label>
      <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
        <button type="submit" className="btn btn-primary" disabled={busy || !name.trim()}>
          {submitLabel}
        </button>
        {onCancel && (
          <button type="button" className="btn btn-secondary" onClick={onCancel}>
            Cancel
          </button>
        )}
      </div>
    </form>
  )
}

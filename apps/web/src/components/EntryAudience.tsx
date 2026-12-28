'use client'

import type { Audience, Entry } from '@/lib/api'
import { whoIsTagged } from '@/lib/audience'
import { CONFIRM_EVERYONE, CONFIRM_PRIVATE, JUST_US_HELP } from '@/lib/entryAudience'

interface Props {
  status: Entry['status']
  /** A draft: what Publish will do. */
  justUs: boolean
  onJustUs: (justUs: boolean) => void
  /** Once published: change who it is for. */
  onChange: (audience: Audience) => void
  /** The names of people tagged who aren't in the diary (row 148). */
  guests?: string[]
  disabled: boolean
}

/** Who an entry is for, under its buttons; for those who can edit the diary. Everyone,
 *  unless a parent says otherwise, so the usual Publish is still one tap. */
export function EntryAudience({ status, justUs, onJustUs, onChange, guests = [], disabled }: Props) {
  if (status === 'draft') {
    return (
      <div className="entry-audience">
        <label>
          <input type="checkbox" checked={justUs} onChange={(e) => onJustUs(e.target.checked)} disabled={disabled} />
          Just for us
        </label>
        {justUs && <span>{JUST_US_HELP}</span>}
      </div>
    )
  }
  const isPrivate = status === 'just_us'
  return (
    <div className="entry-audience">
      <span>
        {isPrivate
          ? 'Only you and the people who can edit this diary can see this entry.'
          : `Everyone in this diary can see this entry${guests.length > 0 ? `, and so can ${whoIsTagged(guests)}` : ''}.`}
      </span>
      <button
        type="button"
        className="btn btn-secondary"
        disabled={disabled}
        onClick={() => {
          if (confirm(isPrivate ? CONFIRM_EVERYONE : CONFIRM_PRIVATE)) onChange(isPrivate ? 'everyone' : 'us')
        }}
      >
        {isPrivate ? 'Share with everyone' : 'Make it just for us'}
      </button>
    </div>
  )
}

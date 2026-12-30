'use client'

import { JUST_US_HELP } from '@/lib/entryAudience'

interface Props {
  justUs: boolean
  onJustUs: (justUs: boolean) => void
  disabled: boolean
}

/** What Publish will do with a draft, beside its buttons. Everyone, unless a parent says
 *  otherwise, so the usual Publish is still one tap. Afterwards: `WhoCanSee`. */
export function EntryAudience({ justUs, onJustUs, disabled }: Props) {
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

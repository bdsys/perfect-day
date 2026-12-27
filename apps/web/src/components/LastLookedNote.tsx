'use client'

import { useState } from 'react'
import { LAST_LOOKED_PROFILE_NOTE } from '@/lib/lastLooked'

const TOLD = 'last-looked-told'

function wasTold(): boolean {
  try {
    return localStorage.getItem(TOLD) === '1'
  } catch {
    return false
  }
}

/** On the Feed, until OK in this browser: for people who joined before the invite page said
 * it. Profile always says it. */
export function LastLookedNote() {
  const [hidden, setHidden] = useState(wasTold)
  if (hidden) return null
  return (
    <section className="card feed-empty phone-notices" aria-label="New: when you last looked">
      <p>{LAST_LOOKED_PROFILE_NOTE}</p>
      <div className="phone-notices-buttons">
        <button
          type="button"
          className="btn btn-secondary"
          onClick={() => {
            try {
              localStorage.setItem(TOLD, '1')
            } catch {}
            setHidden(true)
          }}
        >
          OK
        </button>
      </div>
    </section>
  )
}

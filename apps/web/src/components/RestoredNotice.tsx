'use client'

import { useEffect, useState } from 'react'

const CLOSED = 'restored-notice-closed'

/** Row 67: after we had to go back to a backup, says so on every signed-in page for two
 * weeks (the server decides), until closed in this browser. A later restore says it again. */
export default function RestoredNotice({ night }: { night?: string | null }) {
  const [closed, setClosed] = useState<string | null>(null)

  useEffect(() => {
    try {
      setClosed(localStorage.getItem(CLOSED))
    } catch {}
  }, [])

  if (!night || closed === night) return null

  const day = new Date(`${night}T00:00:00`).toLocaleDateString('en-US', {
    weekday: 'long',
    month: 'long',
    day: 'numeric',
  })

  return (
    <div className="card restored-notice" role="status">
      <p>
        We had to go back to our copy from {day}. Anything you added or changed after that is gone. If you
        deleted something that day, please check it.
      </p>
      <button
        type="button"
        className="btn btn-secondary"
        onClick={() => {
          try {
            localStorage.setItem(CLOSED, night)
          } catch {}
          setClosed(night)
        }}
      >
        OK
      </button>
    </div>
  )
}

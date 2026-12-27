'use client'

import { useEffect, useState } from 'react'
import { api } from '@/lib/api'
import { useFeedSummary } from '@/lib/feed-summary'

type ChildsDay = { day: string; name: string; on: boolean }

/**
 * Row 140: which of the child's own days we suggest an entry for, in the diary's settings under
 * the birth date. Each person who can add entries has their own choices. A tick is saved at
 * once, not with the form around it. Shows nothing when it can't load.
 */
export function ChildsDays({ diaryId }: { diaryId: string }) {
  const { refresh } = useFeedSummary()
  const [days, setDays] = useState<ChildsDay[]>([])
  const [saving, setSaving] = useState<ReadonlySet<string>>(new Set())
  const [failed, setFailed] = useState<string | null>(null) // the day that wasn't saved

  useEffect(() => {
    let live = true
    api.specialDays.childs(diaryId).then(
      (found) => { if (live) setDays(found.days) },
      () => {},
    )
    return () => { live = false }
  }, [diaryId])

  function show(day: string, on: boolean) {
    setDays((all) => all.map((d) => (d.day === day ? { ...d, on } : d)))
  }

  async function turn(day: string, on: boolean) {
    show(day, on)
    setSaving((s) => new Set(s).add(day))
    setFailed(null)
    try {
      await api.specialDays.turn(day, on, diaryId)
      void refresh() // the bell may have a line for it
    } catch {
      show(day, !on)
      setFailed(day)
    } finally {
      setSaving((s) => new Set([...s].filter((d) => d !== day)))
    }
  }

  if (days.length === 0) return null

  return (
    <fieldset className="childs-days" aria-describedby="childs-days-hint">
      <legend className="form-label">Suggest an entry on</legend>
      {days.map((d) => (
        <div key={d.day}>
          <label className="switch-row">
            <span>{d.name}</span>
            <input
              type="checkbox"
              checked={d.on}
              disabled={saving.has(d.day)}
              onChange={(e) => turn(d.day, e.target.checked)}
            />
          </label>
          {failed === d.day && <p className="error-message" role="alert">Couldn’t save that. Try again.</p>}
        </div>
      ))}
      <p id="childs-days-hint" className="special-days-when">
        Saved as you tick. Only you see these choices.
      </p>
    </fieldset>
  )
}

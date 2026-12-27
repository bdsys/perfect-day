'use client'

import { useEffect, useRef, useState } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { api, ApiError, type SpecialDay } from '@/lib/api'
import { useFeedSummary } from '@/lib/feed-summary'
import { limitMessage } from '@/lib/plan'
import { useOnReturn } from '@/lib/useOnReturn'

type Answer = 'skipped' | 'off'

/** "Friday, December 24": the year goes without saying. */
const dayAndMonth = (isoDate: string) =>
  new Date(`${isoDate}T00:00:00`).toLocaleDateString(undefined, { weekday: 'long', month: 'long', day: 'numeric' })

/**
 * Row 140: offers an entry for a special day the diary has none for, on the day and the three
 * after it. For those who can add entries; the server decides which days. Shows nothing until
 * there is something to offer, and nothing when it can't load: the page works without it.
 */
export function SpecialDaysCard({ diaryId }: { diaryId: string }) {
  const router = useRouter()
  const { refresh } = useFeedSummary()
  const [days, setDays] = useState<SpecialDay[]>([])
  // Days answered here stay, with Undo, until the page is left.
  const [answers, setAnswers] = useState<Record<string, Answer>>({})
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState<{ day: string; message: string } | null>(null)
  const busyRef = useRef(false) // two quick taps come before the next render

  useEffect(() => {
    let live = true
    api.specialDays.suggested(diaryId).then(
      (found) => { if (live) setDays(found.days) },
      () => {},
    )
    return () => { live = false }
  }, [diaryId])

  function reload() {
    api.specialDays.suggested(diaryId).then((found) => setDays(found.days), () => {})
  }

  // Back on the page: a day may have passed, or got its entry.
  useOnReturn(() => {
    if (!busyRef.current && Object.keys(answers).length === 0) reload()
  })

  async function run(day: string, act: () => Promise<void>, message: string) {
    if (busyRef.current) return
    busyRef.current = true
    setBusy(true)
    setFailed(null)
    try {
      await act()
      void refresh() // the bell has a line for the same day
    } catch (e: unknown) {
      if (e instanceof ApiError && e.status === 409) reload() // its last day passed meanwhile
      else setFailed({ day, message: limitMessage(e) ?? message })
    }
    busyRef.current = false
    setBusy(false)
  }

  const add = ({ day }: SpecialDay) =>
    run(day, async () => {
      const { entry_id } = await api.specialDays.addEntry(diaryId, day)
      router.push(`/entries/${entry_id}`)
    }, 'Couldn’t add the entry. Try again.')

  const save = ({ day, date, childs }: SpecialDay, answer: Answer, on: boolean) =>
    run(day, async () => {
      const whose = childs ? diaryId : undefined
      await (answer === 'off' ? api.specialDays.turn(day, !on, whose) : api.specialDays.skip(day, date, on, whose))
      setAnswers((all) => {
        const next = { ...all, [day]: answer }
        if (!on) delete next[day]
        return next
      })
    }, 'Couldn’t save that. Try again.')

  if (days.length === 0) return null

  return (
    <section className="card special-days" aria-label="Special days">
      <ul>
        {days.map((d) => {
          const answer = answers[d.day]
          return (
            <li key={d.day}>
              <h2>{d.name}</h2>
              {answer ? (
                <div className="special-days-buttons">
                  <span role="status">
                    {answer === 'off' ? 'Not suggested again.'
                      : d.monthly ? 'Not suggested again this month.' : 'Not suggested again this year.'}
                  </span>
                  <button type="button" className="talk-link" autoFocus disabled={busy} onClick={() => save(d, answer, false)}>
                    Undo
                  </button>
                  {answer === 'off' && (d.childs
                    ? <Link href={`/diaries/${diaryId}/settings`}>Diary settings</Link>
                    : <Link href="/profile/special-days">All special days</Link>)}
                </div>
              ) : (
                <>
                  <p>{`Add an entry for ${dayAndMonth(d.date)}?`}</p>
                  <div className="special-days-buttons">
                    <button type="button" className="btn btn-primary" disabled={busy} onClick={() => add(d)}>
                      Add entry
                    </button>
                    <button type="button" className="talk-link" disabled={busy} onClick={() => save(d, 'skipped', true)}>
                      {d.monthly ? 'Not this month' : 'Not this year'}
                    </button>
                    <button type="button" className="talk-link" disabled={busy} onClick={() => save(d, 'off', true)}>
                      Don’t suggest again
                    </button>
                  </div>
                </>
              )}
              {failed?.day === d.day && <p className="error-message" role="alert">{failed.message}</p>}
            </li>
          )
        })}
      </ul>
    </section>
  )
}

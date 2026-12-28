'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import AppHeader from '@/components/AppHeader'
import { api, type SpecialDayGroup, type SpecialDayList } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { useFeedSummary } from '@/lib/feed-summary'

/** "Fri, Dec 24, 2027" */
const when = (isoDate: string) =>
  new Date(`${isoDate}T00:00:00`).toLocaleDateString(undefined, {
    weekday: 'short', month: 'short', day: 'numeric', year: 'numeric',
  })

/** The groups that start open (row 146). The others start closed on every visit: what someone
 * opens can hint at a family's religion, so it isn't kept. Named as in special_day_list.py. */
const OPEN_AT_FIRST = ['Everybody starts with these', 'Around the year']

/** Row 140: which days we suggest an entry for. Each person's own; nobody else sees them. */
export default function SpecialDaysPage() {
  const { user, loading: authLoading } = useAuth()
  const { refresh } = useFeedSummary()
  const router = useRouter()
  const [groups, setGroups] = useState<SpecialDayGroup[] | null>(null)
  const [diaries, setDiaries] = useState<SpecialDayList['diaries']>([])
  const [loadFailed, setLoadFailed] = useState(false)
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set(OPEN_AT_FIRST))
  const [saving, setSaving] = useState<ReadonlySet<string>>(new Set())
  const [failed, setFailed] = useState<string | null>(null) // the day that wasn't saved

  useEffect(() => {
    if (!authLoading && !user) router.replace('/login')
  }, [authLoading, user, router])

  const userId = user?.id
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (!userId) return
    let live = true
    api.specialDays.list().then(
      (found) => {
        if (!live) return
        setGroups(found.groups)
        setDiaries(found.diaries)
      },
      () => { if (live) setLoadFailed(true) },
    )
    return () => { live = false }
  }, [userId, attempt])

  function tryAgain() {
    setLoadFailed(false)
    setAttempt((n) => n + 1)
  }

  function show(day: string, on: boolean) {
    setGroups((all) => all && all.map((g) => ({ ...g, days: g.days.map((d) => (d.day === day ? { ...d, on } : d)) })))
  }

  function openOrClose(group: string) {
    setOpen((now) => (now.has(group) ? new Set([...now].filter((g) => g !== group)) : new Set(now).add(group)))
  }

  async function turn(group: string, day: string, on: boolean) {
    show(day, on)
    setSaving((s) => new Set(s).add(day))
    setFailed(null)
    try {
      await api.specialDays.turn(day, on)
      void refresh() // the bell may have a line for it
    } catch {
      show(day, !on)
      setFailed(day)
      setOpen((now) => new Set(now).add(group)) // it may have been closed since: the line is in it
    } finally {
      setSaving((s) => new Set([...s].filter((d) => d !== day)))
    }
  }

  if (authLoading || !user) return <div className="loading">Loading…</div>

  return (
    <>
      <AppHeader back={{ href: '/profile', label: '← Profile' }} />
      <div className="page-container">
        <div className="page-header">
          <h1 className="page-title">Special days</h1>
        </div>
        <p style={{ marginBottom: '1.25rem' }}>
          We suggest an entry on each day you tick, and for three days after. Only you see these choices.
        </p>
        {diaries.length > 0 && (
          <p style={{ marginBottom: '1.25rem' }}>
            A child’s birthday is chosen in their diary’s settings:{' '}
            {diaries.map((d, i) => (
              <span key={d.id}>
                {i > 0 && ', '}
                <Link href={`/diaries/${d.id}/settings`}>{d.name}</Link>
              </span>
            ))}
          </p>
        )}
        {loadFailed ? (
          <p className="error-message" role="alert">
            Special days could not be loaded.{' '}
            <button type="button" className="talk-link" onClick={tryAgain}>Try again</button>
          </p>
        ) : !groups ? (
          <p>Loading…</p>
        ) : (
          groups.map((g, i) => {
            const isOpen = open.has(g.name)
            const on = g.days.filter((d) => d.on).length
            return (
            <section key={g.name} className="card profile-section" aria-labelledby={`group-${i}`}>
              <h2 className="special-days-group">
                <button type="button" aria-expanded={isOpen} onClick={() => openOrClose(g.name)}>
                  <span>
                    <span id={`group-${i}`}>{g.name}</span>
                    {!isOpen && on > 0 && <span className="special-days-on"> · {on} on</span>}
                  </span>
                </button>
              </h2>
              {isOpen && g.days.map((d) => (
                <div key={d.day}>
                  <label className="switch-row">
                    <span>
                      {d.name}
                      {d.next_date && <small className="special-days-when">{when(d.next_date)}</small>}
                    </span>
                    <input
                      type="checkbox"
                      checked={d.on}
                      disabled={saving.has(d.day)}
                      onChange={(e) => turn(g.name, d.day, e.target.checked)}
                    />
                  </label>
                  {failed === d.day && <p className="error-message" role="alert">Couldn’t save that. Try again.</p>}
                </div>
              ))}
            </section>
            )
          })
        )}
        <p className="profile-helper">
          Days that follow the moon can be a day off where you are. You can change the date on the entry.
        </p>
      </div>
    </>
  )
}

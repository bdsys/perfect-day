'use client'

import Link from 'next/link'
import type { FoundEntry } from '@/lib/api'
import { formatDate } from '@/lib/date'
import { covers, monthName, monthWeeks } from '@/lib/month'

const WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']
const MAX_DOTS = 3

/** What a screen reader says for a marked day, and a mouse shows on hover. */
function dayLabel(day: string, entries: FoundEntry[]): string {
  const drafts = entries.filter((e) => e.status === 'draft').length
  if (entries.length === 1) return `${formatDate(day)}: ${entries[0].title || '(no title yet)'}${drafts ? ', draft' : ''}`
  return `${formatDate(day)}: ${entries.length} entries${drafts ? `, ${drafts} draft${drafts === 1 ? '' : 's'}` : ''}`
}

interface Props {
  month: string
  entries: FoundEntry[]
  /** The day whose list is open, and the id of that list */
  openDay: string | null
  listId: string
  /** A day with several entries was tapped; a day with one is a link to it. */
  onDay: (day: string) => void
}

/** One month as a real table: only days with entries can be tapped or reached with Tab. */
export function MonthTable({ month, entries, openDay, listId, onDay }: Props) {
  return (
    <table className="month-table">
      <caption className="visually-hidden">{monthName(month)}</caption>
      <thead>
        <tr>
          {WEEKDAYS.map((d) => <th key={d} scope="col" abbr={d}>{d.slice(0, 3)}</th>)}
        </tr>
      </thead>
      <tbody>
        {monthWeeks(month).map((week, i) => (
          <tr key={i}>
            {week.map((day, j) => {
              if (!day) return <td key={j} />
              const number = Number(day.slice(8))
              const here = entries.filter((e) => covers(e, day))
              if (here.length === 0) return <td key={j}>{number}</td>
              const label = dayLabel(day, here)
              const inside = (
                <>
                  <span>{number}</span>
                  <span className="month-dots">
                    {here.slice(0, MAX_DOTS).map((e) => (
                      <span key={e.id} className={`month-dot${e.status === 'draft' ? ' is-draft' : ''}`} />
                    ))}
                  </span>
                </>
              )
              return (
                <td key={j}>
                  {here.length === 1 ? (
                    <Link href={`/entries/${here[0].id}?month=${encodeURIComponent(month)}`} className="month-day" aria-label={label} title={label}>{inside}</Link>
                  ) : (
                    <button type="button" className="month-day" aria-label={label} title={label}
                      aria-expanded={openDay === day} aria-controls={openDay === day ? listId : undefined}
                      onClick={() => onDay(day)}>{inside}</button>
                  )}
                </td>
              )
            })}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

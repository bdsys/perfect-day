export function formatDate(d: string): string {
  return new Date(d + 'T00:00:00').toLocaleDateString(undefined, {
    weekday: 'long',
    year: 'numeric',
    month: 'long',
    day: 'numeric',
  })
}

/**
 * Render an entry's date or date range. If endDate is null/undefined or
 * equal to startDate, returns just the formatted start date. Otherwise
 * returns "<start> – <end>" with an en-dash separator.
 */
export function formatDateRange(
  startDate: string,
  endDate: string | null | undefined,
): string {
  if (!endDate || endDate === startDate) {
    return formatDate(startDate)
  }
  return `${formatDate(startDate)} – ${formatDate(endDate)}`
}

/** An ISO timestamp as "Nov 29" in the browser's zone. */
export function formatShortDate(iso: string): string {
  return new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
}

/** A day ("2026-03-14") as "Mar 14, 2026", the way the browser writes it. */
export function formatDay(d: string): string {
  return new Date(d + 'T00:00:00').toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
}

/** A list's date ("2026-03-14") as "Sat 14 Mar". UTC, so the day never shifts with the browser's zone. */
export function formatListDate(isoDate: string): string {
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'UTC',
    weekday: 'short',
    day: 'numeric',
    month: 'short',
  }).formatToParts(new Date(`${isoDate}T00:00:00Z`))
  const get = (t: string) => parts.find((p) => p.type === t)?.value ?? ''
  return `${get('weekday')} ${get('day')} ${get('month')}`
}

/** "14:00:00" or "14:00" as "2:00 pm". */
export function formatClockTime(t: string): string {
  const [h, m] = t.split(':').map(Number)
  return `${h % 12 === 0 ? 12 : h % 12}:${String(m).padStart(2, '0')} ${h < 12 ? 'am' : 'pm'}`
}

/** `dateInZone` for many instants: making the formatter is the slow part, so it is made once. */
export function datesInZone(tz?: string): (instant: Date | string) => string {
  const format = new Intl.DateTimeFormat('en-CA', { timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit' })
  return (instant) => format.format(new Date(instant))
}

/** The calendar date ("2026-12-02") an instant falls on in the zone `tz`, or in the browser's. */
export function dateInZone(instant: Date | string, tz?: string): string {
  return datesInZone(tz)(instant)
}

// Months are "2026-03" and days "2026-03-14", as the API sends them. All of it is counted in
// UTC, so a month never starts a day early in some time zone.

export function isMonth(value: string | null): value is string {
  return value !== null && /^\d{4}-(0[1-9]|1[0-2])$/.test(value) && !value.startsWith('0000')
}

export function addMonths(month: string, by: number): string {
  const [y, m] = month.split('-').map(Number)
  const total = y * 12 + (m - 1) + by
  return `${String(Math.floor(total / 12)).padStart(4, '0')}-${String((total % 12) + 1).padStart(2, '0')}`
}

/** "March 2026" */
export function monthName(month: string): string {
  return new Date(`${month}-01T00:00:00Z`).toLocaleDateString(undefined, { timeZone: 'UTC', month: 'long', year: 'numeric' })
}

/** The month's days in rows of seven, Sunday first; null before its first day and after its last. */
export function monthWeeks(month: string): Array<Array<string | null>> {
  const first = new Date(`${month}-01T00:00:00Z`)
  const afterLast = new Date(first)
  afterLast.setUTCMonth(first.getUTCMonth() + 1)
  const count = Math.round((afterLast.getTime() - first.getTime()) / 86_400_000)
  const cells: Array<string | null> = Array(first.getUTCDay()).fill(null)
  for (let d = 1; d <= count; d += 1) cells.push(`${month}-${String(d).padStart(2, '0')}`)
  while (cells.length % 7 !== 0) cells.push(null)
  return Array.from({ length: cells.length / 7 }, (_, i) => cells.slice(i * 7, i * 7 + 7))
}

/** Whether the entry is about this day; one over several days is about each of them. */
export function covers(entry: { entry_date: string; entry_end_date: string | null }, day: string): boolean {
  return entry.entry_date <= day && day <= (entry.entry_end_date ?? entry.entry_date)
}

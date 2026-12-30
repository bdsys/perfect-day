import type { Photo } from './api'
import { datesInZone } from './date'
import { monthName } from './month'

/** The library photos of one day, or those without a date (`day` is null). */
export interface PhotoDay<P extends Photo = Photo> {
  day: string | null
  photos: P[]
}

const MORE_PHOTOS = 24

/** Whole days between a day and an entry's; 0 on any of its days. */
function daysAway(day: string, start: string, end: string | null): number {
  const last = end ?? start
  if (day >= start && day <= last) return 0
  const nearest = day < start ? start : last
  return Math.abs(Date.parse(day) - Date.parse(nearest)) / 86_400_000
}

/**
 * The library by day, nearest to the entry first (row 146): the entry's own days, then the
 * days around it, the earlier one on a tie, and photos without a date last. A photo belongs
 * to the day it was here, not in UTC. Within a day, in the order they were taken.
 */
export function photoDays(photos: Photo[], start: string, end: string | null): PhotoDay[] {
  const { byDay, undated } = grouped(photos)
  const days = byDay.sort((a, b) => daysAway(a.day!, start, end) - daysAway(b.day!, start, end) || a.day!.localeCompare(b.day!))
  return [...days, ...undated]
}

/** The whole library by day (row 156): the newest day first, photos without a date last. */
export function libraryDays<P extends Photo>(photos: P[]): PhotoDay<P>[] {
  const { byDay, undated } = grouped(photos)
  return [...byDay.sort((a, b) => b.day!.localeCompare(a.day!)), ...undated]
}

/** One month of `libraryDays`, or the photos without a date. */
export interface PhotoMonth<P extends Photo = Photo> {
  /** "2012-08"; "none" without a date. */
  key: string
  year: string | null
  name: string
  count: number
  days: PhotoDay<P>[]
}

export function libraryMonths<P extends Photo>(days: PhotoDay<P>[]): PhotoMonth<P>[] {
  const months = new Map<string, PhotoMonth<P>>()
  for (const d of days) {
    const key = d.day?.slice(0, 7) ?? 'none'
    let month = months.get(key)
    if (!month) {
      month = { key, year: d.day?.slice(0, 4) ?? null, name: d.day ? monthName(key) : 'No date', count: 0, days: [] }
      months.set(key, month)
    }
    month.count += d.photos.length
    month.days.push(d)
  }
  return [...months.values()]
}

/** On paper: more than this takes a printer, and a server that makes each picture, too long. */
export const PRINT_MAX = 100

/** What a large library prints: from the month on screen on, how many photos of each day.
 *  null: all of it. */
export function printedDays(months: PhotoMonth[], from: string): Map<string, number> | null {
  if (months.reduce((n, m) => n + m.count, 0) <= PRINT_MAX) return null
  const of = new Map<string, number>()
  let left = PRINT_MAX
  for (const month of months.slice(Math.max(0, months.findIndex((m) => m.key === from)))) {
    for (const d of month.days) {
      of.set(d.day ?? 'none', Math.min(left, d.photos.length))
      left -= Math.min(left, d.photos.length)
    }
  }
  return of
}

/** Each day's photos in the order they were taken, and those without a date in one group. */
function grouped<P extends Photo>(photos: P[]): { byDay: PhotoDay<P>[]; undated: PhotoDay<P>[] } {
  const byDay = new Map<string, P[]>()
  const undated: P[] = []
  const dayOf = datesInZone()
  for (const p of photos) {
    if (!p.taken_at) {
      undated.push(p)
      continue
    }
    const day = dayOf(p.taken_at)
    const same = byDay.get(day)
    if (same) same.push(p)
    else byDay.set(day, [p])
  }
  return {
    byDay: [...byDay].map(([day, of]) => ({ day, photos: of.sort((a, b) => Date.parse(a.taken_at!) - Date.parse(b.taken_at!)) })),
    undated: undated.length > 0 ? [{ day: null, photos: undated }] : [],
  }
}

export function isEntryDay(day: string | null, start: string, end: string | null): boolean {
  return day !== null && daysAway(day, start, end) === 0
}

/** How many days to show at first: the entry's own, or the nearest one when it has none. */
export function daysAtFirst(days: PhotoDay[], start: string, end: string | null): number {
  return days.filter((d) => isEntryDay(d.day, start, end)).length || 1
}

/** How many days to show after "Show more": enough for 24 more photos, or all of them. */
export function showMore(days: PhotoDay[], shown: number): number {
  let added = 0
  let count = shown
  while (count < days.length && added < MORE_PHOTOS) added += days[count++].photos.length
  return count
}

import type { Photo } from '../api'
import { photoDays, daysAtFirst, showMore } from '../photoDays'

const photo = (id: string, taken_at: string | null): Photo => ({
  id, mime_type: 'image/jpeg', bytes: 1, taken_at, lat: null, lon: null, source: 'upload',
  finalized_at: '', created_at: '', deleted_at: null, has_thumbnail: true,
})
/** Noon on a day here, in the browser's zone. */
const noon = (id: string, day: string) => photo(id, new Date(`${day}T12:00:00`).toISOString())
const shape = (photos: Photo[], start: string, end: string | null = null) =>
  photoDays(photos, start, end).map((d) => [d.day, d.photos.map((p) => p.id)])

describe('photoDays', () => {
  it('puts the entry’s day first, then the nearest, the earlier one on a tie, and no date last', () => {
    expect(shape([
      photo('none', null), noon('far', '2026-05-01'), noon('after', '2026-05-17'),
      noon('before', '2026-05-15'), noon('same', '2026-05-16'),
    ], '2026-05-16')).toEqual([
      ['2026-05-16', ['same']], ['2026-05-15', ['before']], ['2026-05-17', ['after']],
      ['2026-05-01', ['far']], [null, ['none']],
    ])
  })

  it('lists a day’s photos in the order they were taken', () => {
    const at = (id: string, time: string) => photo(id, new Date(`2026-05-16T${time}`).toISOString())
    expect(shape([at('late', '18:00:00'), at('early', '08:00:00')], '2026-05-16')).toEqual([
      ['2026-05-16', ['early', 'late']],
    ])
  })

  it('files a photo under the day it was here, however late or early', () => {
    const at = (id: string, time: string) => photo(id, new Date(`2026-05-16T${time}`).toISOString())
    expect(shape([at('a', '00:05:00'), at('b', '23:55:00')], '2026-05-16')).toEqual([
      ['2026-05-16', ['a', 'b']],
    ])
  })

  it('an entry of several days has them all first, in order', () => {
    expect(shape([
      noon('next', '2026-05-19'), noon('d3', '2026-05-18'), noon('d1', '2026-05-16'),
    ], '2026-05-16', '2026-05-18').map(([day]) => day)).toEqual(['2026-05-16', '2026-05-18', '2026-05-19'])
  })
})

describe('daysAtFirst', () => {
  const days = (...on: (string | null)[]) => on.map((day) => ({ day, photos: [] }))
  it('is the entry’s own days', () => {
    expect(daysAtFirst(days('2026-05-16', '2026-05-18', '2026-05-19'), '2026-05-16', '2026-05-18')).toBe(2)
  })
  it('is the nearest one when the entry has none', () => {
    expect(daysAtFirst(days('2026-05-19', null), '2026-05-16', null)).toBe(1)
  })
})

describe('showMore', () => {
  const of = (...sizes: number[]) => sizes.map((n) => ({ day: null, photos: Array(n).fill(null) as Photo[] }))
  it('adds days until 24 more photos show', () => {
    expect(showMore(of(5, 10, 13, 1, 1), 1)).toBe(4)
  })
  it('stops at the last day', () => {
    expect(showMore(of(5, 1, 1), 1)).toBe(3)
  })
})

it('sorts a library of 3,000 with one date formatter, not one per photo', () => {
  const made = jest.spyOn(Intl, 'DateTimeFormat')
  photoDays(Array.from({ length: 3000 }, (_, i) => noon(`p${i}`, '2026-05-16')), '2026-05-16', null)
  expect(made.mock.calls.length).toBeLessThan(5)
  made.mockRestore()
})

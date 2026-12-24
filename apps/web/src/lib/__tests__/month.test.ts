import { addMonths, covers, isMonth, monthName, monthWeeks } from '../month'

it('knows a month from anything else', () => {
  expect(['2026-01', '2026-12', '0001-01'].every(isMonth)).toBe(true)
  expect([null, '', '2026-13', '2026-00', '0000-01', '2026-1', '2026-03-01', 'march'].some(isMonth)).toBe(false)
})

it('steps over the year', () => {
  expect(addMonths('2026-01', -1)).toBe('2025-12')
  expect(addMonths('2025-12', 1)).toBe('2026-01')
  expect(addMonths('2026-05', 1)).toBe('2026-06')
})

it('names the right month behind UTC (tests run in Los Angeles)', () => {
  expect(monthName('2026-03')).toBe('March 2026')
})

it('puts each day under its weekday', () => {
  const march = monthWeeks('2026-03') // starts on a Sunday, ends on a Tuesday
  expect(march).toHaveLength(5)
  expect(march[0]).toEqual(['01', '02', '03', '04', '05', '06', '07'].map((d) => `2026-03-${d}`))
  expect(march[4]).toEqual(['2026-03-29', '2026-03-30', '2026-03-31', null, null, null, null])
  expect(monthWeeks('2026-02')).toHaveLength(4) // exactly four weeks
  expect(monthWeeks('2026-08')).toHaveLength(6) // Saturday the 1st to Monday the 31st
  expect(monthWeeks('2028-02').flat().filter(Boolean)).toHaveLength(29)
  expect(monthWeeks('2026-12').flat().filter(Boolean)).toHaveLength(31)
})

it('covers every day of a range, ends included', () => {
  const trip = { entry_date: '2026-01-30', entry_end_date: '2026-02-02' }
  expect(['2026-01-29', '2026-01-30', '2026-02-01', '2026-02-02', '2026-02-03'].map((d) => covers(trip, d))).toEqual([
    false, true, true, true, false,
  ])
  const day = { entry_date: '2026-01-30', entry_end_date: null }
  expect(covers(day, '2026-01-30')).toBe(true)
  expect(covers(day, '2026-01-31')).toBe(false)
})

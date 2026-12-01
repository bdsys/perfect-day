import { formatListDate, formatClockTime } from '../date'

describe('formatListDate', () => {
  it('formatListDate keeps the day in Los Angeles', () => {
    // jest.global-setup.js runs every test in America/Los_Angeles, behind UTC.
    expect(Intl.DateTimeFormat().resolvedOptions().timeZone).toBe('America/Los_Angeles')
    expect(formatListDate('2026-03-14')).toBe('Sat 14 Mar')
    expect(formatListDate('2026-12-01')).toBe('Tue 1 Dec')
  })
})

describe('formatClockTime', () => {
  it('shows the API time as 2:00 pm', () => {
    expect(formatClockTime('14:00:00')).toBe('2:00 pm')
    expect(formatClockTime('09:30')).toBe('9:30 am')
    expect(formatClockTime('00:05:00')).toBe('12:05 am')
    expect(formatClockTime('12:00:00')).toBe('12:00 pm')
  })
})

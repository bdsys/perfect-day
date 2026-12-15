/** @jest-environment node */
import { directionsUrl, googleCalendarUrl, invitationIcs, type CalendarParty } from '../invitationCalendar'

const party: CalendarParty = {
  title: "Emma's 6th birthday",
  starts_at: '2030-12-20T22:00:00Z',
  ends_at: '2030-12-21T00:30:00Z',
  place: 'Jump Zone',
  address: '123 Main St, Seattle, WA',
  note: 'Bring socks; no shoes on the trampolines',
}
const URL_ = 'https://perfectday.andrewlass.com/p/tok123'
const NOW = new Date('2030-12-01T08:09:10Z')

describe('invitationIcs (RFC 5545)', () => {
  const ics = invitationIcs(party, { url: URL_, uid: 'abc@perfect-day', now: NOW })
  const lines = ics.split('\r\n')

  it('is one VEVENT in a VCALENDAR, with CRLF line ends', () => {
    expect(lines[0]).toBe('BEGIN:VCALENDAR')
    expect(lines).toContain('VERSION:2.0')
    expect(lines).toContain('BEGIN:VEVENT')
    expect(lines).toContain('END:VEVENT')
    expect(ics.endsWith('END:VCALENDAR\r\n')).toBe(true)
    expect(ics.replace(/\r\n/g, '')).not.toMatch(/\n/)
  })

  it('carries the times as UTC instants', () => {
    expect(lines).toContain('DTSTART:20301220T220000Z')
    expect(lines).toContain('DTEND:20301221T003000Z')
    expect(lines).toContain('DTSTAMP:20301201T080910Z')
    expect(lines).toContain('UID:abc@perfect-day')
  })

  it('escapes commas, semicolons and backslashes in text', () => {
    expect(lines).toContain("SUMMARY:Emma's 6th birthday")
    expect(lines).toContain('LOCATION:Jump Zone\\, 123 Main St\\, Seattle\\, WA')
    const unfolded = ics.replace(/\r\n /g, '')
    expect(unfolded).toContain('DESCRIPTION:Bring socks\\; no shoes on the trampolines\\n\\n')
    expect(invitationIcs({ ...party, title: 'a\\b' }, { url: URL_, uid: 'u', now: NOW })).toContain('SUMMARY:a\\\\b')
  })

  it("links back to the invitation and says it has the latest details (Andrew, 2026-12-14)", () => {
    const unfolded = ics.replace(/\r\n /g, '')
    expect(unfolded).toContain(`URL:${URL_}`)
    expect(unfolded).toContain(`The invitation always has the latest details: ${URL_}`)
  })

  it('folds lines longer than 75 octets', () => {
    const long = invitationIcs({ ...party, note: 'x'.repeat(300) }, { url: URL_, uid: 'u', now: NOW })
    for (const line of long.split('\r\n')) expect(new TextEncoder().encode(line).length).toBeLessThanOrEqual(75)
    expect(long.replace(/\r\n /g, '')).toContain('x'.repeat(300))
  })

  it('never splits a multi-byte character when folding', () => {
    const long = invitationIcs({ ...party, title: 'ü'.repeat(80) }, { url: URL_, uid: 'u', now: NOW })
    for (const line of long.split('\r\n')) {
      expect(new TextEncoder().encode(line).length).toBeLessThanOrEqual(75)
      expect(line).not.toContain('�')
    }
    expect(long.replace(/\r\n /g, '')).toContain(`SUMMARY:${'ü'.repeat(80)}`)
  })

  it('leaves out what the invitation does not have', () => {
    const bare = invitationIcs(
      { ...party, ends_at: null, place: null, address: null, note: null },
      { url: URL_, uid: 'u', now: NOW },
    )
    expect(bare).not.toContain('DTEND')
    expect(bare).not.toContain('LOCATION')
    expect(bare.replace(/\r\n /g, '')).toContain(`DESCRIPTION:The invitation always has the latest details: ${URL_}`)
  })

  it('an invitation made before row 107 uses its one place line as the location', () => {
    const old = invitationIcs({ ...party, place: "Grandma's, 4 Oak Ave", address: null }, { url: URL_, uid: 'u', now: NOW })
    expect(old).toContain("LOCATION:Grandma's\\, 4 Oak Ave")
  })
})

describe('googleCalendarUrl', () => {
  it("fills Google Calendar's new-event form", () => {
    const u = new URL(googleCalendarUrl(party, URL_))
    expect(u.origin + u.pathname).toBe('https://calendar.google.com/calendar/render')
    expect(u.searchParams.get('action')).toBe('TEMPLATE')
    expect(u.searchParams.get('text')).toBe("Emma's 6th birthday")
    expect(u.searchParams.get('dates')).toBe('20301220T220000Z/20301221T003000Z')
    expect(u.searchParams.get('location')).toBe('Jump Zone, 123 Main St, Seattle, WA')
    expect(u.searchParams.get('details')).toBe(
      `Bring socks; no shoes on the trampolines\n\nThe invitation always has the latest details: ${URL_}`,
    )
  })

  it('with no end time, starts and ends at the start (nothing made up)', () => {
    const u = new URL(googleCalendarUrl({ ...party, ends_at: null, place: null, address: null }, URL_))
    expect(u.searchParams.get('dates')).toBe('20301220T220000Z/20301220T220000Z')
    expect(u.searchParams.has('location')).toBe(false)
  })
})

describe('directionsUrl', () => {
  it('asks Google Maps for directions to the place and address', () => {
    const u = new URL(directionsUrl('Jump Zone', '123 Main St, Seattle')!)
    expect(u.origin + u.pathname).toBe('https://www.google.com/maps/dir/')
    expect(u.searchParams.get('api')).toBe('1')
    expect(u.searchParams.get('destination')).toBe('Jump Zone, 123 Main St, Seattle')
  })

  it('uses the one place line of an invitation made before', () => {
    expect(new URL(directionsUrl('4 Oak Ave', null)!).searchParams.get('destination')).toBe('4 Oak Ave')
    expect(new URL(directionsUrl(null, '9 Pine Rd')!).searchParams.get('destination')).toBe('9 Pine Rd')
  })

  it('has nothing to point at without a place or an address', () => {
    expect(directionsUrl(null, null)).toBeNull()
    expect(directionsUrl('  ', '')).toBeNull()
  })
})

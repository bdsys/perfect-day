// Row 107: Add to Calendar and Get Directions on a guest's invitation page.
//
// Both calendar routes give the guest's calendar its own copy: a later change to the party
// does not reach it. So the event carries the invitation's link (Andrew, 2026-12-14: include
// it), with a line saying the invitation always has the latest details.

export interface CalendarParty {
  title: string
  /** UTC instants from the API (ISO 8601). */
  starts_at: string
  ends_at: string | null
  place: string | null
  address: string | null
  note: string | null
}

const LATEST = 'The invitation always has the latest details:'

/** "Jump Zone, 123 Main St", the one place line of an older invitation, or null. */
export function locationText(place: string | null, address: string | null): string | null {
  const parts = [place, address].map((s) => s?.trim()).filter((s): s is string => !!s)
  return parts.length ? parts.join(', ') : null
}

function details(party: CalendarParty, url: string): string {
  const note = party.note?.trim()
  return note ? `${note}\n\n${LATEST} ${url}` : `${LATEST} ${url}`
}

/** 2030-12-20T22:00:00Z → 20301220T220000Z (RFC 5545 UTC form; Google uses it too). */
function basicUtc(iso: string | Date): string {
  return new Date(iso).toISOString().replace(/[-:]/g, '').replace(/\.\d{3}/, '')
}

/** RFC 5545 § 3.3.11: backslash, semicolon, comma and newline are escaped in TEXT. */
function escapeText(s: string): string {
  return s.replace(/\\/g, '\\\\').replace(/;/g, '\\;').replace(/,/g, '\\,').replace(/\r?\n/g, '\\n')
}

/** RFC 5545 § 3.1: lines over 75 octets continue on the next line after CRLF and a space. */
function utf8Length(ch: string): number {
  const c = ch.codePointAt(0)!
  return c < 0x80 ? 1 : c < 0x800 ? 2 : c < 0x10000 ? 3 : 4
}

function fold(line: string): string {
  const out: string[] = []
  let current = ''
  let size = 0
  for (const ch of line) {
    const n = utf8Length(ch)
    // A continuation line starts with a space, which counts toward its 75.
    const limit = out.length === 0 ? 75 : 74
    if (size + n > limit) {
      out.push(current)
      current = ''
      size = 0
    }
    current += ch
    size += n
  }
  out.push(current)
  return out.join('\r\n ')
}

export function invitationIcs(
  party: CalendarParty,
  { url, uid, now = new Date() }: { url: string; uid: string; now?: Date },
): string {
  const where = locationText(party.place, party.address)
  const lines = [
    'BEGIN:VCALENDAR',
    'VERSION:2.0',
    'PRODID:-//Perfect Day//Invitation//EN',
    'CALSCALE:GREGORIAN',
    'METHOD:PUBLISH',
    'BEGIN:VEVENT',
    `UID:${uid}`,
    `DTSTAMP:${basicUtc(now)}`,
    `DTSTART:${basicUtc(party.starts_at)}`,
    // No end time: DTSTART alone is an event that ends when it starts (RFC 5545 § 3.6.1);
    // we don't make up a length.
    ...(party.ends_at ? [`DTEND:${basicUtc(party.ends_at)}`] : []),
    `SUMMARY:${escapeText(party.title)}`,
    ...(where ? [`LOCATION:${escapeText(where)}`] : []),
    `DESCRIPTION:${escapeText(details(party, url))}`,
    `URL:${url}`,
    'END:VEVENT',
    'END:VCALENDAR',
  ]
  return lines.map(fold).join('\r\n') + '\r\n'
}

/** Google Calendar's prefilled new-event form; the guest saves it in their own calendar. */
export function googleCalendarUrl(party: CalendarParty, url: string): string {
  const start = basicUtc(party.starts_at)
  const end = party.ends_at ? basicUtc(party.ends_at) : start
  const params = new URLSearchParams({
    action: 'TEMPLATE',
    text: party.title,
    dates: `${start}/${end}`,
    details: details(party, url),
  })
  const where = locationText(party.place, party.address)
  if (where) params.set('location', where)
  return `https://calendar.google.com/calendar/render?${params.toString()}`
}

/**
 * Google Maps directions (https://developers.google.com/maps/documentation/urls/get-started):
 * opens the Maps app on a phone that has it, the website otherwise.
 */
export function directionsUrl(place: string | null, address: string | null): string | null {
  const where = locationText(place, address)
  if (!where) return null
  return `https://www.google.com/maps/dir/?${new URLSearchParams({ api: '1', destination: where }).toString()}`
}

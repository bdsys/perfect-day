import { createHash } from 'node:crypto'
import { fetchPublicPageUncached, UNAVAILABLE } from '@/lib/publicApi'
import { invitationIcs } from '@/lib/invitationCalendar'
import { SITE_URL } from '@/lib/site'

// Row 107: the invitation as a calendar file, for Apple Calendar, Outlook and the rest.
// Served from the web app (not the API) so a phone opens it from the page's own address.

export const dynamic = 'force-dynamic'

const PRIVATE_HEADERS = {
  'Cache-Control': 'no-store',
  'Referrer-Policy': 'no-referrer',
  'X-Robots-Tag': 'noindex, nofollow',
}

function plain(status: number, text: string): Response {
  return new Response(text, { status, headers: { 'Content-Type': 'text/plain; charset=utf-8', ...PRIVATE_HEADERS } })
}

export async function GET(request: Request, { params }: { params: Promise<{ token: string }> }) {
  const { token } = await params
  // Caddy sets X-Forwarded-For to exactly the visitor's address; the API's per-IP limit counts them.
  const ip = request.headers.get('x-forwarded-for')?.split(',')[0]?.trim() || null
  const page = await fetchPublicPageUncached(token, ip)
  if (page === UNAVAILABLE) return plain(503, 'Please try again in a minute.')
  if (page?.kind !== 'party') return plain(404, 'This link is no longer active.')
  if (page.party.cancelled) return plain(410, 'This party is cancelled.')

  // Stable per invitation link, so a calendar that matches on UID can replace an older copy;
  // a hash, so the link itself is not repeated in it.
  const uid = `${createHash('sha256').update(token).digest('hex').slice(0, 32)}@perfect-day`
  const url = `${SITE_URL}/p/${encodeURIComponent(token)}`
  const body = invitationIcs(page.party, { url, uid })
  return new Response(body, {
    status: 200,
    headers: {
      'Content-Type': 'text/calendar; charset=utf-8',
      // inline, not attachment: iPhone Safari offers a text/calendar response it is shown to Apple
      // Calendar, where an attachment may only be saved to Files. Desktop browsers, which can't
      // show it, download it either way. (Not yet checked on a phone: row 107's Verify.)
      'Content-Disposition': 'inline; filename="invitation.ics"',
      ...PRIVATE_HEADERS,
    },
  })
}

/** @jest-environment node */
import { GET } from '../route'
import { fetchPublicPageUncached } from '@/lib/publicApi'

jest.mock('@/lib/publicApi', () => ({
  UNAVAILABLE: 'unavailable',
  fetchPublicPageUncached: jest.fn(),
}))
const fetchPage = fetchPublicPageUncached as jest.Mock

const party = {
  title: 'Pool party', party_date: '2030-06-01', start_time: '14:00:00', end_time: null,
  starts_at: '2030-06-01T21:00:00Z', ends_at: null, place: 'The pool', address: '1 Lake Rd', note: null,
  rsvp_by: null, no_gifts: false, cancelled: false, rsvp_open: true, photos_open: false, shared_by: 'Sam',
  coming: 0, wish_list: null, questions: [],
}

const call = (token: string, headers: Record<string, string> = {}) =>
  GET(new Request(`http://web/p/${token}/calendar.ics`, { headers }), { params: Promise.resolve({ token }) })

beforeEach(() => fetchPage.mockReset())

it('serves the party as a calendar file that is never cached or indexed', async () => {
  fetchPage.mockResolvedValue({ kind: 'party', party })
  const res = await call('tok', { 'x-forwarded-for': '203.0.113.9, 10.0.0.1' })
  expect(res.status).toBe(200)
  expect(res.headers.get('content-type')).toBe('text/calendar; charset=utf-8')
  expect(res.headers.get('content-disposition')).toBe('attachment; filename="invitation.ics"')
  expect(res.headers.get('cache-control')).toBe('no-store')
  expect(res.headers.get('x-robots-tag')).toContain('noindex')
  const body = (await res.text()).replace(/\r\n /g, '')
  expect(body).toContain('SUMMARY:Pool party')
  expect(body).toContain('DTSTART:20300601T210000Z')
  expect(body).toContain('LOCATION:The pool\\, 1 Lake Rd')
  expect(body).toContain('URL:https://perfectday.andrewlass.com/p/tok')
  // The visitor's address goes on to the API's per-IP limit.
  expect(fetchPage).toHaveBeenCalledWith('tok', '203.0.113.9')
})

it('the UID is stable for one link, differs between links, and does not hold the token', async () => {
  fetchPage.mockResolvedValue({ kind: 'party', party })
  const uid = async (t: string) => (await (await call(t)).text()).match(/UID:(.+)\r\n/)![1]
  const a1 = await uid('secret-token-a')
  expect(await uid('secret-token-a')).toBe(a1)
  expect(await uid('secret-token-b')).not.toBe(a1)
  expect(a1).not.toContain('secret-token-a')
  expect(a1).toMatch(/^[0-9a-f]{32}@perfect-day$/)
})

it('a dead link, another kind of link, a cancelled party, or the API down', async () => {
  fetchPage.mockResolvedValueOnce(null)
  expect((await call('x')).status).toBe(404)
  fetchPage.mockResolvedValueOnce({ kind: 'wish_list', wish_list: {} })
  expect((await call('x')).status).toBe(404)
  fetchPage.mockResolvedValueOnce({ kind: 'party', party: { ...party, cancelled: true } })
  expect((await call('x')).status).toBe(410)
  fetchPage.mockResolvedValueOnce('unavailable')
  expect((await call('x')).status).toBe(503)
})

import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import PublicInvitation from '../[token]/PublicInvitation'
import type { PublicPartyData } from '@/lib/publicApi'

const wishList = {
  title: "Emma's list",
  list_date: '2026-03-14',
  pasted_list_url: null,
  shared_by: 'Sam',
  items: [{ id: 'i1', name: 'Lego set', url: null, note: null, many: false, taken: false, claim_count: 0 }],
}

const party: PublicPartyData = {
  title: "Emma's party",
  party_date: '2026-03-14',
  start_time: '14:00:00',
  end_time: '16:30:00',
  starts_at: '2026-03-14T21:00:00Z',
  ends_at: '2026-03-14T23:30:00Z',
  place: '12 Oak Street',
  address: null,
  note: 'Bring a swimsuit',
  rsvp_by: '2026-03-10',
  no_gifts: false,
  cancelled: false,
  rsvp_open: true,
  photos_open: true,
  shared_by: 'Sam',
  coming: 12,
  wish_list: wishList,
  questions: [],
}

function jsonRes(status: number, body: unknown) {
  return { status, ok: status < 400, json: async () => body }
}

const QUESTIONS = [
  { id: 'q1', prompt: 'Pizza or pasta?', kind: 'one' as const, choices: [{ id: 'c1', label: 'Pizza' }, { id: 'c2', label: 'Pasta' }] },
]
const withQuestions: PublicPartyData = { ...party, questions: QUESTIONS }

const mine = { name: 'Dana', answer: 'yes', adults: 2, children: 1, food_note: 'nuts' }

beforeEach(() => {
  localStorage.clear()
  window.history.replaceState(null, '', '/p/tok')
  global.fetch = jest.fn() as unknown as typeof fetch
})

describe('PublicInvitation', () => {
  it('shows details, count and the attached list', () => {
    render(<PublicInvitation token="tok" initial={party} />)
    expect(screen.getByRole('heading', { level: 1, name: /You're invited/ })).toBeInTheDocument()
    expect(screen.getByText("Emma's party")).toBeInTheDocument()
    expect(screen.getByText('Sat 14 Mar')).toBeInTheDocument()
    expect(screen.getByText(/2:00 pm.*4:30 pm/)).toBeInTheDocument()
    expect(screen.getByText('12 Oak Street')).toBeInTheDocument()
    expect(screen.getByText('Bring a swimsuit')).toBeInTheDocument()
    expect(screen.getByText('RSVP by Tue 10 Mar')).toBeInTheDocument()
    expect(screen.getByText('12 coming')).toBeInTheDocument()
    expect(screen.queryByText('No gifts, please')).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Wish list' })).toBeInTheDocument()
    expect(screen.getByText('Lego set')).toBeInTheDocument()
    expect(screen.getByRole('form', { name: 'Your answer' })).toBeInTheDocument()
    // The place is plain text, never a link.
    expect(screen.getByText('12 Oak Street').closest('a')).toBeNull()
  })

  it('shows "1 coming" and nothing for 0', () => {
    const { unmount } = render(<PublicInvitation token="tok" initial={{ ...party, coming: 1 }} />)
    expect(screen.getByText('1 coming')).toBeInTheDocument()
    unmount()
    render(<PublicInvitation token="tok" initial={{ ...party, coming: 0 }} />)
    expect(screen.queryByText(/coming/)).not.toBeInTheDocument()
  })

  it('no gifts shows "No gifts, please"', () => {
    render(<PublicInvitation token="tok" initial={{ ...party, no_gifts: true, wish_list: null }} />)
    expect(screen.getByText('No gifts, please')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Wish list' })).not.toBeInTheDocument()
  })

  it('shows the photos section, closed note before the start, none when cancelled', () => {
    const { unmount } = render(<PublicInvitation token="tok" initial={party} />)
    expect(screen.getByRole('heading', { name: 'Add your photos' })).toBeInTheDocument()
    expect(screen.getByLabelText('Choose photos')).toBeInTheDocument()
    unmount()
    const r2 = render(<PublicInvitation token="tok" initial={{ ...party, photos_open: false }} />)
    expect(screen.getByText('You can add photos here once the party starts.')).toBeInTheDocument()
    expect(screen.queryByLabelText('Choose photos')).not.toBeInTheDocument()
    r2.unmount()
    render(<PublicInvitation token="tok" initial={{ ...party, cancelled: true, photos_open: false }} />)
    expect(screen.queryByRole('heading', { name: 'Add your photos' })).not.toBeInTheDocument()
  })

  it('cancelled: a sender with their link still sees and deletes their own photos', async () => {
    window.history.replaceState(null, '', '/p/tok#photos=sec')
    const fetchMock = jest.fn(async (url: string, init: RequestInit = {}) => {
      if (url.includes('/thumb')) return { status: 200, ok: true, blob: async () => new Blob(['x']) }
      if (init.method === 'DELETE') return { status: 204, ok: true, json: async () => ({}) }
      if (url.endsWith('/photos')) {
        return jsonRes(200, { name: 'Dana', photos: [{ id: 'd', status: 'ready', created_at: 'x' }] })
      }
      return jsonRes(404, { detail: 'rsvp_not_found' })
    })
    global.fetch = fetchMock as unknown as typeof fetch
    jest.spyOn(URL, 'createObjectURL').mockImplementation(() => 'blob:1')
    jest.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
    render(<PublicInvitation token="tok" initial={{ ...party, cancelled: true, photos_open: false }} />)
    expect(await screen.findByRole('button', { name: 'Delete' })).toBeInTheDocument()
    expect(window.location.hash).toBe('')
    expect(screen.getByText('This party is cancelled')).toBeInTheDocument()
    expect(screen.queryByLabelText('Choose photos')).not.toBeInTheDocument()
    expect(screen.queryByText('You can add photos here once the party starts.')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Delete' })).not.toBeInTheDocument())
    expect(
      fetchMock.mock.calls.some(([u, i]) => (i as RequestInit | undefined)?.method === 'DELETE' && String(u).endsWith('/photos/d')),
    ).toBe(true)
  })

  it('cancelled: no photos section and no photo request for someone without a link', () => {
    render(<PublicInvitation token="tok" initial={{ ...party, cancelled: true, photos_open: false }} />)
    expect(screen.queryByRole('region', { name: 'Add your photos' })).not.toBeInTheDocument()
    expect(screen.queryByText(/photos/i)).not.toBeInTheDocument()
    expect((global.fetch as jest.Mock).mock.calls.some(([u]) => String(u).includes('/photos'))).toBe(false)
  })

  it('cancelled shows only title, date and "This party is cancelled"', () => {
    render(
      <PublicInvitation
        token="tok"
        initial={{ ...party, cancelled: true, rsvp_open: false, place: null, note: null, wish_list: null, coming: null }}
      />,
    )
    expect(screen.getByText("Emma's party")).toBeInTheDocument()
    expect(screen.getByText('Sat 14 Mar')).toBeInTheDocument()
    expect(screen.getByText('This party is cancelled')).toBeInTheDocument()
    expect(screen.queryByRole('form')).not.toBeInTheDocument()
    expect(screen.queryByText(/coming/)).not.toBeInTheDocument()
    expect(screen.queryByText(/RSVP by/)).not.toBeInTheDocument()
    expect(screen.queryByText(/pm/)).not.toBeInTheDocument()
  })

  it('reads #rsvp, remembers it, clears the address bar', async () => {
    window.history.replaceState(null, '', '/p/tok#rsvp=SECRET1')
    ;(global.fetch as jest.Mock).mockResolvedValue(jsonRes(200, mine))
    render(<PublicInvitation token="tok" initial={party} />)
    expect(await screen.findByText('Your answer')).toBeInTheDocument()
    expect(JSON.parse(localStorage.getItem('pd-rsvps')!)).toEqual({ tok: 'SECRET1' })
    expect(window.location.hash).toBe('')
    expect(window.location.pathname).toBe('/p/tok')
    const [url, init] = (global.fetch as jest.Mock).mock.calls[0]
    expect(url).toMatch(/\/v1\/public\/tok\/rsvp$/)
    expect(url).not.toContain('SECRET1')
    expect(init.headers['X-Rsvp-Secret']).toBe('SECRET1')
    expect(screen.getByRole('button', { name: 'Delete my answer' })).toBeInTheDocument()
  })

  it('after RSVP shows the private link with Copy', async () => {
    ;(global.fetch as jest.Mock).mockResolvedValue(jsonRes(201, { rsvp_id: 'r1', secret: 'S3CRET' }))
    const writeText = jest.fn().mockResolvedValue(undefined)
    Object.assign(navigator, { clipboard: { writeText } })
    render(<PublicInvitation token="tok" initial={party} />)
    fireEvent.change(screen.getByLabelText('Your name'), { target: { value: 'Dana' } })
    fireEvent.click(screen.getByLabelText('Yes'))
    fireEvent.click(screen.getByRole('button', { name: 'Save my answer' }))
    expect(await screen.findByText('Keep this link to change or delete your answer:')).toBeInTheDocument()
    expect(screen.getByText("Don't share it: it opens your answer.")).toBeInTheDocument()
    const link = `${window.location.origin}/p/tok#rsvp=S3CRET`
    expect(screen.getByText(link)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Copy' }))
    expect(writeText).toHaveBeenCalledWith(link)
    const [url, init] = (global.fetch as jest.Mock).mock.calls[0]
    expect(url).toMatch(/\/v1\/public\/tok\/rsvps$/)
    expect(JSON.parse(init.body)).toMatchObject({ name: 'Dana', answer: 'yes' })
    expect(JSON.parse(localStorage.getItem('pd-rsvps')!)).toEqual({ tok: 'S3CRET' })
  })

  it('forgets a secret the parent removed', async () => {
    localStorage.setItem('pd-rsvps', JSON.stringify({ tok: 'OLD' }))
    ;(global.fetch as jest.Mock).mockResolvedValue(jsonRes(404, { detail: 'rsvp_not_found' }))
    render(<PublicInvitation token="tok" initial={party} />)
    await waitFor(() => expect(JSON.parse(localStorage.getItem('pd-rsvps')!)).toEqual({}))
    expect(screen.getByRole('form', { name: 'Your answer' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Delete my answer' })).not.toBeInTheDocument()
  })

  it.each([500, 429])('a failed lookup (%s) never shows the new-answer form or creates a second RSVP', async (status) => {
    localStorage.setItem('pd-rsvps', JSON.stringify({ tok: 'KEEP' }))
    ;(global.fetch as jest.Mock).mockResolvedValue(jsonRes(status, { detail: 'oops' }))
    render(<PublicInvitation token="tok" initial={party} />)
    expect(await screen.findByText("We couldn't load your answer. Please try again in a minute.")).toBeInTheDocument()
    expect(screen.queryByRole('form', { name: 'Your answer' })).not.toBeInTheDocument()
    expect(JSON.parse(localStorage.getItem('pd-rsvps')!)).toEqual({ tok: 'KEEP' })
    ;(global.fetch as jest.Mock).mockResolvedValue(jsonRes(200, mine))
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('button', { name: 'Delete my answer' })).toBeInTheDocument()
    const calls = (global.fetch as jest.Mock).mock.calls
    expect(calls.filter((c) => c[1]?.method === 'POST')).toHaveLength(0)
    expect(calls.filter((c) => /\/rsvp$/.test(c[0]))).toHaveLength(2)
  })

  it('a change answered rsvp_not_found forgets the secret and shows the empty form', async () => {
    localStorage.setItem('pd-rsvps', JSON.stringify({ tok: 'S' }))
    ;(global.fetch as jest.Mock).mockResolvedValueOnce(jsonRes(200, mine))
    render(<PublicInvitation token="tok" initial={party} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Change' }))
    ;(global.fetch as jest.Mock).mockResolvedValue(jsonRes(404, { detail: 'rsvp_not_found' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save my answer' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('That answer was already removed.')
    expect(JSON.parse(localStorage.getItem('pd-rsvps')!)).toEqual({})
    expect(screen.getByLabelText('Your name')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Delete my answer' })).not.toBeInTheDocument()
  })

  it('rsvp closed hides the form but keeps Delete', async () => {
    localStorage.setItem('pd-rsvps', JSON.stringify({ tok: 'S' }))
    ;(global.fetch as jest.Mock).mockResolvedValue(jsonRes(200, mine))
    render(<PublicInvitation token="tok" initial={{ ...party, rsvp_open: false }} />)
    const del = await screen.findByRole('button', { name: 'Delete my answer' })
    expect(screen.queryByRole('form', { name: 'Your answer' })).not.toBeInTheDocument()
    ;(global.fetch as jest.Mock).mockResolvedValue({ status: 204, ok: true, json: async () => ({}) })
    fireEvent.click(del)
    await waitFor(() => expect(JSON.parse(localStorage.getItem('pd-rsvps')!)).toEqual({}))
    const call = (global.fetch as jest.Mock).mock.calls.find((c) => c[1]?.method === 'DELETE')
    expect(call[1].headers['X-Rsvp-Secret']).toBe('S')
  })

  it('rsvp closed with no answer says answers are closed, no form', () => {
    render(<PublicInvitation token="tok" initial={{ ...party, rsvp_open: false }} />)
    expect(screen.queryByRole('form')).not.toBeInTheDocument()
    expect(screen.getByText('Answers are closed for this party.')).toBeInTheDocument()
  })

  it('shows plain copy for a full party', async () => {
    ;(global.fetch as jest.Mock).mockResolvedValue(jsonRes(409, { detail: 'party_full' }))
    render(<PublicInvitation token="tok" initial={party} />)
    fireEvent.change(screen.getByLabelText('Your name'), { target: { value: 'Dana' } })
    fireEvent.click(screen.getByLabelText('No'))
    fireEvent.click(screen.getByRole('button', { name: 'Save my answer' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('This party has all the answers it can take.')
  })
  it('says adult and child in the singular, and children in the plural', async () => {
    localStorage.setItem('pd-rsvps', JSON.stringify({ tok: 'S1' }))
    ;(global.fetch as jest.Mock).mockResolvedValue(jsonRes(200, { ...mine, adults: 1, children: 2 }))
    render(<PublicInvitation token="tok" initial={party} />)
    expect(await screen.findByText(/Dana: Yes \(1 adult, 2 children\)/)).toBeInTheDocument()
  })

  it('says 2 adults and 1 child', async () => {
    localStorage.setItem('pd-rsvps', JSON.stringify({ tok: 'S1' }))
    ;(global.fetch as jest.Mock).mockResolvedValue(jsonRes(200, { ...mine, adults: 2, children: 1 }))
    render(<PublicInvitation token="tok" initial={party} />)
    expect(await screen.findByText(/Dana: Yes \(2 adults, 1 child\)/)).toBeInTheDocument()
  })

  it('a Maybe with nobody counted shows no counts', async () => {
    localStorage.setItem('pd-rsvps', JSON.stringify({ tok: 'S1' }))
    ;(global.fetch as jest.Mock).mockResolvedValue(jsonRes(200, { ...mine, answer: 'maybe', adults: 0, children: 0 }))
    render(<PublicInvitation token="tok" initial={party} />)
    const line = await screen.findByText(/Dana: Maybe/)
    expect(line.textContent).not.toMatch(/\(0 adults|\(/)
  })

  it('sends poll answers with a new RSVP', async () => {
    ;(global.fetch as jest.Mock).mockResolvedValue(jsonRes(201, { rsvp_id: 'r1', secret: 'S3CRET' }))
    render(<PublicInvitation token="tok" initial={withQuestions} />)
    fireEvent.change(screen.getByLabelText('Your name'), { target: { value: 'Dana' } })
    fireEvent.click(screen.getByLabelText('Yes'))
    fireEvent.click(screen.getByRole('radio', { name: 'Pasta' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save my answer' }))
    await screen.findByText('Keep this link to change or delete your answer:')
    const [, init] = (global.fetch as jest.Mock).mock.calls[0]
    expect(JSON.parse(init.body).poll).toEqual([{ question_id: 'q1', choice_ids: ['c2'], text: null }])
  })

  it('loads own poll through the private link', async () => {
    localStorage.setItem('pd-rsvps', JSON.stringify({ tok: 'S1' }))
    ;(global.fetch as jest.Mock).mockResolvedValue(
      jsonRes(200, { ...mine, poll: [{ question_id: 'q1', choice_ids: ['c1'], text: null }] }),
    )
    render(<PublicInvitation token="tok" initial={withQuestions} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Change' }))
    expect(screen.getByRole('radio', { name: 'Pizza' })).toBeChecked()
  })

  it('shows own poll answers after saving', async () => {
    ;(global.fetch as jest.Mock).mockImplementation(async (_url: string, init: RequestInit = {}) =>
      init.method === 'POST'
        ? jsonRes(201, { rsvp_id: 'r1', secret: 'S3CRET' })
        : jsonRes(200, { kind: 'party', party: withQuestions }),
    )
    render(<PublicInvitation token="tok" initial={withQuestions} />)
    fireEvent.change(screen.getByLabelText('Your name'), { target: { value: 'Dana' } })
    fireEvent.click(screen.getByLabelText('Yes'))
    fireEvent.click(screen.getByRole('radio', { name: 'Pasta' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save my answer' }))
    expect(await screen.findByText('Pizza or pasta?: Pasta')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Change' })).toBeInTheDocument()
  })

  it.each([true, false])('shows own poll answers after reopening via the private link (open: %s)', async (rsvp_open) => {
    localStorage.setItem('pd-rsvps', JSON.stringify({ tok: 'S1' }))
    ;(global.fetch as jest.Mock).mockResolvedValue(
      jsonRes(200, { ...mine, poll: [{ question_id: 'q1', choice_ids: ['c1'], text: null }] }),
    )
    render(<PublicInvitation token="tok" initial={{ ...withQuestions, rsvp_open }} />)
    expect(await screen.findByText('Pizza or pasta?: Pizza')).toBeInTheDocument()
  })

  it('shows no poll answers for a No', async () => {
    localStorage.setItem('pd-rsvps', JSON.stringify({ tok: 'S1' }))
    ;(global.fetch as jest.Mock).mockResolvedValue(
      jsonRes(200, { ...mine, answer: 'no', adults: 0, children: 0, poll: [{ question_id: 'q1', choice_ids: ['c1'], text: null }] }),
    )
    render(<PublicInvitation token="tok" initial={withQuestions} />)
    expect(await screen.findByText('Dana: No')).toBeInTheDocument()
    expect(screen.queryByText(/Pizza or pasta\?/)).not.toBeInTheDocument()
  })

  it('shows the questions-changed message and reloads', async () => {
    const changed = [{ id: 'q1', prompt: 'Pizza or pasta?', kind: 'one', choices: [{ id: 'c9', label: 'Salad' }] }]
    const fetchMock = jest.fn(async (url: string, init: RequestInit = {}) => {
      if (init.method === 'POST') return jsonRes(422, { detail: 'invalid_poll' })
      return jsonRes(200, { kind: 'party', party: { ...party, questions: changed } })
    })
    global.fetch = fetchMock as unknown as typeof fetch
    render(<PublicInvitation token="tok" initial={withQuestions} />)
    fireEvent.change(screen.getByLabelText('Your name'), { target: { value: 'Dana' } })
    fireEvent.click(screen.getByLabelText('Yes'))
    fireEvent.click(screen.getByRole('radio', { name: 'Pasta' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save my answer' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The questions just changed. Please check your answers and save again.',
    )
    expect(await screen.findByRole('radio', { name: 'Salad' })).not.toBeChecked()
    expect(screen.queryByRole('radio', { name: 'Pasta' })).not.toBeInTheDocument()
    expect(fetchMock.mock.calls.filter(([u, init]) => /\/v1\/public\/tok$/.test(u) && !init?.method)).toHaveLength(1)
    expect(screen.getByLabelText('Your name')).toHaveValue('Dana')
    expect(screen.getByLabelText('Yes')).toBeChecked()
  })

  it('cancelled page shows no questions', () => {
    render(<PublicInvitation token="tok" initial={{ ...party, cancelled: true, questions: null }} />)
    expect(screen.queryByText('Pizza or pasta?')).not.toBeInTheDocument()
    expect(screen.getByText('This party is cancelled')).toBeInTheDocument()
  })
})

describe('Get directions and Add to calendar (row 107)', () => {
  const venue = { ...party, place: 'Jump Zone', address: '123 Main St, Seattle' }

  it('shows the address under the place, and a directions link to both', () => {
    render(<PublicInvitation token="tok" initial={venue} />)
    expect(screen.getByText('Jump Zone')).toBeInTheDocument()
    expect(screen.getByText('123 Main St, Seattle')).toBeInTheDocument()
    const link = screen.getByRole('link', { name: 'Get directions' })
    const u = new URL(link.getAttribute('href')!)
    expect(u.hostname).toBe('www.google.com')
    expect(u.searchParams.get('destination')).toBe('Jump Zone, 123 Main St, Seattle')
    // The page's address holds the link's secret: never sent on to Google.
    expect(link.getAttribute('rel')).toContain('noreferrer')
  })

  it('an invitation made before has directions from its one place line', () => {
    render(<PublicInvitation token="tok" initial={party} />)
    const u = new URL(screen.getByRole('link', { name: 'Get directions' }).getAttribute('href')!)
    expect(u.searchParams.get('destination')).toBe('12 Oak Street')
  })

  it('no place and no address: no directions, but the calendar links stay', () => {
    render(<PublicInvitation token="tok" initial={{ ...party, place: null, address: null }} />)
    expect(screen.queryByRole('link', { name: 'Get directions' })).toBeNull()
    expect(screen.getByRole('link', { name: 'Add to calendar' })).toBeInTheDocument()
  })

  it('offers the calendar file and a Google Calendar form that link back to the invitation', () => {
    render(<PublicInvitation token="tok/1" initial={venue} />)
    expect(screen.getByRole('link', { name: 'Add to calendar' })).toHaveAttribute('href', '/p/tok%2F1/calendar.ics')
    const google = screen.getByRole('link', { name: 'Add to Google Calendar' })
    expect(google.getAttribute('rel')).toContain('noreferrer')
    const u = new URL(google.getAttribute('href')!)
    expect(u.hostname).toBe('calendar.google.com')
    expect(u.searchParams.get('dates')).toBe('20260314T210000Z/20260314T233000Z')
    expect(u.searchParams.get('details')).toContain('The invitation always has the latest details: https://perfectday.andrewlass.com/p/tok%2F1')
  })

  it('a cancelled party offers neither', () => {
    render(<PublicInvitation token="tok" initial={{ ...venue, cancelled: true, photos_open: false }} />)
    expect(screen.queryByRole('link', { name: 'Get directions' })).toBeNull()
    expect(screen.queryByRole('link', { name: /Add to/ })).toBeNull()
  })
})

it('without a start instant (an older API) the calendar links are hidden and the page still shows', () => {
  const { starts_at: _drop, ...older } = { ...party }
  void _drop
  render(<PublicInvitation token="tok" initial={older as unknown as PublicPartyData} />)
  expect(screen.getByText("Emma's party")).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: /Add to/ })).toBeNull()
  expect(screen.getByRole('link', { name: 'Get directions' })).toBeInTheDocument()
})

import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import PartyPage from '../[partyId]/page'
import { api, ApiError, type Party, type Rsvp } from '@/lib/api'

jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return {
    ...actual,
    api: {
      diaries: { get: jest.fn() },
      auth: { updateProfile: jest.fn() },
      wishLists: { list: jest.fn() },
      friends: { list: () => Promise.resolve({ friends: [], links: [] }) },
      parties: {
        get: jest.fn(), update: jest.fn(), remove: jest.fn(),
        publish: jest.fn(), unpublish: jest.fn(), cancel: jest.fn(), uncancel: jest.fn(),
        linkOff: jest.fn(), newLink: jest.fn(),
        rsvp: jest.fn(), deleteMyRsvp: jest.fn(), removeRsvp: jest.fn(),
        addQuestion: jest.fn(), updateQuestion: jest.fn(), deleteQuestion: jest.fn(),
      },
    },
  }
})

const mockRefreshUser = jest.fn()
const mockSignedIn = () => ({
  user: { id: 'u1', email: 'a@b.com' },
  loading: false,
  refreshUser: () => Promise.resolve(mockRefreshUser()),
})
let mockAuth = mockSignedIn()
jest.mock('@/lib/auth-context', () => ({ useAuth: () => mockAuth }))

const mockPush = jest.fn()
jest.mock('next/navigation', () => {
  const router = { push: (p: string) => mockPush(p), replace: jest.fn() }
  return { useRouter: () => router, useParams: () => ({ diaryId: 'diary-1', partyId: 'party-1' }) }
})

const rsvp = (over: Partial<Rsvp> = {}): Rsvp => ({
  id: 'r1', name: 'Gran', signed_in: false, answer: 'yes', adults: 2, children: 1,
  food_note: 'no nuts', poll: [], updated_at: '2026-03-01T00:00:00Z', ...over,
})
const party = (over: Partial<Party> = {}): Party => ({
  id: 'party-1', diary_id: 'diary-1', title: 'Pool party', party_date: '2026-03-14',
  start_time: '14:00:00', end_time: '16:00:00', place: 'The pool', address: null, note: 'Bring towels',
  rsvp_by: '2026-03-10', no_gifts: false, status: 'published', cancelled: false, rsvp_open: true,
  coming: 3, wish_list: null, my_rsvp: null, questions: [], rsvps: [rsvp()], link: { token: 't', path: '/p/t' },
  shared_by: 'Andrew', ...over,
})
const diary = (over: object = {}) => ({
  id: 'diary-1', name: 'Emma diary', role: 'owner', owner_name: 'Andrew', plan: { read_only: false, plan_name: 'Free' }, ...over,
})
const viewerDiary = () => diary({ role: 'viewer', plan: null })
const asViewer = (over: Partial<Party> = {}) =>
  party({ rsvps: null, link: null, ...over })

function setup(p: Party, d: object = diary()) {
  ;(api.diaries.get as jest.Mock).mockResolvedValue(d)
  ;(api.parties.get as jest.Mock).mockResolvedValue(p)
  ;(api.wishLists.list as jest.Mock).mockResolvedValue([
    { id: 'wl1', diary_id: 'diary-1', title: 'Birthday list', list_date: '2026-03-14', status: 'published', item_count: 2 },
    { id: 'wl2', diary_id: 'diary-1', title: 'Secret draft', list_date: '2026-03-14', status: 'draft', item_count: 0 },
  ])
}

beforeEach(() => {
  jest.resetAllMocks()
  mockAuth = mockSignedIn()
})

describe('PartyPage', () => {
  it('manager sees every answer with its food note and the totals', async () => {
    setup(party({
      coming: 3,
      rsvps: [rsvp(), rsvp({ id: 'r2', name: 'Uncle Bob', answer: 'maybe', adults: 1, children: 0, food_note: '' }), rsvp({ id: 'r3', name: 'Cat', answer: 'no', adults: 0, children: 0, food_note: '' })],
    }))
    render(<PartyPage />)
    const table = await screen.findByRole('table')
    expect(within(table).getByText('Gran')).toBeInTheDocument()
    expect(within(table).getByText('no nuts')).toBeInTheDocument()
    expect(within(table).getByText('Uncle Bob')).toBeInTheDocument()
    expect(within(table).getAllByRole('button', { name: 'Remove' })).toHaveLength(3)
    expect(screen.getByText('3 coming')).toBeInTheDocument()
    expect(screen.getByText('Yes: 1 · Maybe: 1 · No: 1')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Unpublish' })).toBeInTheDocument()
    expect(screen.getByLabelText('Invitation link')).toHaveValue(`${window.location.origin}/p/t`)
  })

  it('a manager on a published, open party also gets their own form, sent without a name', async () => {
    setup(party())
    ;(api.parties.rsvp as jest.Mock).mockResolvedValue(party({ my_rsvp: rsvp({ id: 'mine', signed_in: true }) }))
    render(<PartyPage />)
    expect(await screen.findByRole('table')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('radio', { name: 'Yes' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save my answer' }))
    await waitFor(() =>
      expect(api.parties.rsvp).toHaveBeenCalledWith('party-1', { answer: 'yes', adults: 1, children: 0, food_note: '', poll: [] }),
    )
    expect((api.parties.rsvp as jest.Mock).mock.calls[0][1]).not.toHaveProperty('name')
  })

  it('invalid_poll: shows the message, reloads the questions once and keeps the typed answer', async () => {
    const oldQ = [{ id: 'q1', prompt: 'Pizza or pasta?', kind: 'one' as const, choices: [{ id: 'c1', label: 'Pizza' }, { id: 'c2', label: 'Pasta' }] }]
    const newQ = [{ id: 'q1', prompt: 'Pizza or pasta?', kind: 'one' as const, choices: [{ id: 'c1', label: 'Pizza' }, { id: 'c9', label: 'Salad' }] }]
    setup(party({ questions: oldQ }))
    ;(api.parties.get as jest.Mock).mockResolvedValueOnce(party({ questions: oldQ })).mockResolvedValue(party({ questions: newQ }))
    ;(api.parties.rsvp as jest.Mock).mockRejectedValue(new ApiError(422, 'invalid_poll', 'invalid_poll'))
    render(<PartyPage />)
    await screen.findByRole('table')
    fireEvent.click(screen.getByRole('radio', { name: 'Yes' }))
    fireEvent.change(screen.getByLabelText('Children'), { target: { value: '2' } })
    fireEvent.click(screen.getByRole('radio', { name: 'Pasta' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save my answer' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The questions just changed. Please check your answers and save again.')
    expect(await screen.findByRole('radio', { name: 'Salad' })).toBeInTheDocument()
    expect(screen.queryByRole('radio', { name: 'Pasta' })).not.toBeInTheDocument()
    expect(api.parties.get).toHaveBeenCalledTimes(2)
    expect(screen.getByRole('radio', { name: 'Yes' })).toBeChecked()
    expect(screen.getByLabelText('Children')).toHaveValue(2)
  })

  it('a manager gets no answer form on a draft, a cancelled or a closed party', async () => {
    setup(party({ status: 'draft', link: null }))
    const { unmount } = render(<PartyPage />)
    await screen.findByRole('button', { name: 'Publish' })
    expect(screen.queryByRole('radio', { name: 'Yes' })).not.toBeInTheDocument()
    unmount()
    setup(party({ cancelled: true, rsvp_open: false }))
    const second = render(<PartyPage />)
    await screen.findByRole('button', { name: 'Undo cancel' })
    expect(screen.queryByRole('radio', { name: 'Yes' })).not.toBeInTheDocument()
    second.unmount()
    setup(party({ rsvp_open: false }))
    render(<PartyPage />)
    expect(await screen.findByText('RSVPs are closed.')).toBeInTheDocument()
  })

  it('a manager sees no "coming" text when every answer is No', async () => {
    setup(party({ coming: 0, rsvps: [rsvp({ answer: 'no', adults: 0, children: 0, food_note: '' })] }))
    render(<PartyPage />)
    await screen.findByRole('table')
    expect(screen.queryByText(/coming/)).not.toBeInTheDocument()
    expect(screen.getByText('Yes: 0 · Maybe: 0 · No: 1')).toBeInTheDocument()
  })

  it('manager removes an answer after confirming, then reloads', async () => {
    jest.spyOn(window, 'confirm').mockReturnValue(true)
    setup(party())
    ;(api.parties.removeRsvp as jest.Mock).mockResolvedValue(undefined)
    render(<PartyPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(api.parties.removeRsvp).toHaveBeenCalledWith('r1'))
    await waitFor(() => expect(api.parties.get).toHaveBeenCalledTimes(2))
  })

  it('viewer sees the details, no answers, and gets the form', async () => {
    setup(asViewer({ wish_list: { id: 'wl1', title: 'Birthday list' } }), viewerDiary())
    render(<PartyPage />)
    expect(await screen.findByRole('heading', { name: 'Pool party' })).toBeInTheDocument()
    expect(screen.getByText(/Sat 14 Mar/)).toBeInTheDocument()
    expect(screen.getByText(/2:00 pm/)).toBeInTheDocument()
    expect(screen.getByText('The pool')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Birthday list' })).toHaveAttribute('href', '/diaries/diary-1/wish-lists/wl1')
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.queryByText('Gran')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Unpublish' })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Invitation link')).not.toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'Yes' })).toBeInTheDocument()
    expect(screen.queryByLabelText('Your name')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('radio', { name: 'Maybe' }))
    expect(screen.getByText(/Only Andrew and the people helping/)).toBeInTheDocument()
  })

  it('a viewer sees neither editor nor results', async () => {
    const questions = [{ id: 'q1', prompt: 'Which food?', kind: 'one' as const, choices: [{ id: 'c1', label: 'Pizza' }, { id: 'c2', label: 'Cake' }] }]
    setup(asViewer({ questions }), viewerDiary())
    render(<PartyPage />)
    expect(await screen.findByRole('heading', { name: 'Pool party' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Questions for guests' })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Questions' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Add a question' })).not.toBeInTheDocument()
  })

  it('a manager sees the question editor and the results', async () => {
    const questions = [{ id: 'q1', prompt: 'Which food?', kind: 'one' as const, choices: [{ id: 'c1', label: 'Pizza' }, { id: 'c2', label: 'Cake' }] }]
    setup(party({ questions, rsvps: [rsvp({ poll: [{ question_id: 'q1', choice_ids: ['c1'], text: null }] })] }))
    render(<PartyPage />)
    expect(await screen.findByRole('heading', { name: 'Questions for guests' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Questions' })).toBeInTheDocument()
    expect(screen.getByText('Pizza · 1: Gran')).toBeInTheDocument()
  })

  it('viewer saves an answer without a name and sees it as theirs', async () => {
    setup(asViewer(), viewerDiary())
    ;(api.parties.rsvp as jest.Mock).mockResolvedValue(
      asViewer({ my_rsvp: rsvp({ id: 'mine', name: 'Sam', signed_in: true, adults: 1, children: 0, food_note: '' }) }),
    )
    render(<PartyPage />)
    fireEvent.click(await screen.findByRole('radio', { name: 'Yes' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save my answer' }))
    await waitFor(() =>
      expect(api.parties.rsvp).toHaveBeenCalledWith('party-1', { answer: 'yes', adults: 1, children: 0, food_note: '', poll: [] }),
    )
    expect(await screen.findByRole('button', { name: 'Delete my answer' })).toBeInTheDocument()
  })

  it('viewer can delete their own answer', async () => {
    setup(asViewer({ my_rsvp: rsvp({ id: 'mine' }) }), viewerDiary())
    ;(api.parties.get as jest.Mock)
      .mockResolvedValueOnce(asViewer({ my_rsvp: rsvp({ id: 'mine' }) }))
      .mockResolvedValueOnce(asViewer())
    ;(api.parties.deleteMyRsvp as jest.Mock).mockResolvedValue(undefined)
    render(<PartyPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Delete my answer' }))
    await waitFor(() => expect(api.parties.deleteMyRsvp).toHaveBeenCalledWith('party-1'))
    expect(await screen.findByRole('button', { name: 'Save my answer' })).toBeDisabled()
  })

  it('a full party shows a sentence, not the code', async () => {
    setup(asViewer(), viewerDiary())
    ;(api.parties.rsvp as jest.Mock).mockRejectedValue(new ApiError(409, 'party_full', 'party_full'))
    render(<PartyPage />)
    fireEvent.click(await screen.findByRole('radio', { name: 'No' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save my answer' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('This party has the most answers it can take (100).')
  })

  it('a cancelled party says so and shows no form, place or note', async () => {
    setup(asViewer({ cancelled: true, rsvp_open: false, place: null, note: null, wish_list: null, coming: 0 }), viewerDiary())
    render(<PartyPage />)
    expect(await screen.findByText('This party is cancelled')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Pool party' })).toBeInTheDocument()
    expect(screen.queryByRole('radio', { name: 'Yes' })).not.toBeInTheDocument()
    expect(screen.queryByText('The pool')).not.toBeInTheDocument()
  })

  it('closed RSVPs show no form but still let a guest delete their answer', async () => {
    setup(asViewer({ rsvp_open: false, my_rsvp: rsvp({ id: 'mine' }) }), viewerDiary())
    render(<PartyPage />)
    expect(await screen.findByText('RSVPs are closed.')).toBeInTheDocument()
    expect(screen.queryByRole('radio', { name: 'Yes' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Delete my answer' })).toBeInTheDocument()
  })

  it("closed RSVPs show the member's own poll answers, but not for a No", async () => {
    const questions = [{ id: 'q1', prompt: 'Pizza or pasta?', kind: 'one' as const, choices: [{ id: 'c1', label: 'Pizza' }, { id: 'c2', label: 'Pasta' }] }]
    const poll = [{ question_id: 'q1', choice_ids: ['c2'], text: null }]
    setup(asViewer({ rsvp_open: false, questions, my_rsvp: rsvp({ id: 'mine', poll }) }), viewerDiary())
    const { unmount } = render(<PartyPage />)
    expect(await screen.findByText('Pizza or pasta?: Pasta')).toBeInTheDocument()
    unmount()
    setup(asViewer({ rsvp_open: false, questions, my_rsvp: rsvp({ id: 'mine', answer: 'no', poll }) }), viewerDiary())
    render(<PartyPage />)
    expect(await screen.findByText('RSVPs are closed.')).toBeInTheDocument()
    expect(screen.queryByText(/Pizza or pasta\?/)).not.toBeInTheDocument()
  })

  it('manager cancels with a confirm and can undo', async () => {
    jest.spyOn(window, 'confirm').mockReturnValue(true)
    setup(party())
    ;(api.parties.cancel as jest.Mock).mockResolvedValue(party({ cancelled: true, rsvp_open: false, place: null, note: null }))
    ;(api.parties.uncancel as jest.Mock).mockResolvedValue(party())
    render(<PartyPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel party' }))
    expect(await screen.findByText('This party is cancelled')).toBeInTheDocument()
    expect(api.parties.cancel).toHaveBeenCalledWith('party-1')
    fireEvent.click(screen.getByRole('button', { name: 'Undo cancel' }))
    await waitFor(() => expect(api.parties.uncancel).toHaveBeenCalledWith('party-1'))
    expect(await screen.findByRole('button', { name: 'Cancel party' })).toBeInTheDocument()
  })

  it('the wish-list picker offers only published lists, plus No gifts and Neither', async () => {
    setup(party({ status: 'draft', link: null }))
    render(<PartyPage />)
    const picker = await screen.findByLabelText('Gifts')
    const options = within(picker).getAllByRole('option').map((o) => o.textContent)
    expect(options).toEqual(['Neither', 'No gifts, please', 'Birthday list'])
  })

  it('saves details; choosing a list sends the list and no_gifts false', async () => {
    setup(party({ status: 'draft', link: null }))
    ;(api.parties.update as jest.Mock).mockResolvedValue(party({ status: 'draft', link: null }))
    render(<PartyPage />)
    fireEvent.change(await screen.findByLabelText('Gifts'), { target: { value: 'wl1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save details' }))
    await waitFor(() => expect(api.parties.update).toHaveBeenCalled())
    expect(api.parties.update).toHaveBeenCalledWith('party-1', expect.objectContaining({
      title: 'Pool party', start_time: '14:00', end_time: '16:00', wish_list_id: 'wl1', no_gifts: false,
    }))
  })

  it('an attached list that was unpublished still shows, selected, and says so', async () => {
    setup(party({ status: 'draft', link: null, wish_list: { id: 'wl2', title: 'Draft list' } }))
    render(<PartyPage />)
    const picker = await screen.findByLabelText('Gifts')
    expect(picker).toHaveValue('wl2')
    expect(within(picker).getByRole('option', { name: "Draft list (not published, so guests don't see it)" })).toBeInTheDocument()
  })

  it('saving other details leaves the gifts out; changing the gifts sends them', async () => {
    setup(party({ status: 'draft', link: null, wish_list: { id: 'wl2', title: 'Draft list' } }))
    ;(api.parties.update as jest.Mock).mockResolvedValue(party({ status: 'draft', link: null, wish_list: { id: 'wl2', title: 'Draft list' } }))
    render(<PartyPage />)
    fireEvent.change(await screen.findByLabelText('Starts'), { target: { value: '15:00' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save details' }))
    await waitFor(() => expect(api.parties.update).toHaveBeenCalledTimes(1))
    const body = (api.parties.update as jest.Mock).mock.calls[0][1]
    expect(body.start_time).toBe('15:00')
    expect(body).not.toHaveProperty('wish_list_id')
    expect(body).not.toHaveProperty('no_gifts')
    fireEvent.change(screen.getByLabelText('Gifts'), { target: { value: 'wl1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save details' }))
    await waitFor(() => expect(api.parties.update).toHaveBeenCalledTimes(2))
    expect((api.parties.update as jest.Mock).mock.calls[1][1]).toEqual(
      expect.objectContaining({ wish_list_id: 'wl1', no_gifts: false }),
    )
  })

  it('Neither detaches a No gifts choice', async () => {
    setup(party({ status: 'draft', link: null, no_gifts: true }))
    ;(api.parties.update as jest.Mock).mockResolvedValue(party({ status: 'draft', link: null }))
    render(<PartyPage />)
    const picker = await screen.findByLabelText('Gifts')
    expect(picker).toHaveValue('none')
    fireEvent.change(picker, { target: { value: '' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save details' }))
    await waitFor(() => expect(api.parties.update).toHaveBeenCalledTimes(1))
    expect((api.parties.update as jest.Mock).mock.calls[0][1]).toEqual(
      expect.objectContaining({ wish_list_id: null, no_gifts: false }),
    )
  })

  it('publishing without a name asks the owner for one, then publishes', async () => {
    setup(party({ status: 'draft', link: null }))
    ;(api.parties.publish as jest.Mock)
      .mockRejectedValueOnce(new ApiError(409, 'display_name_required', 'display_name_required', { caller_is_owner: true }))
      .mockResolvedValueOnce(party())
    ;(api.auth.updateProfile as jest.Mock).mockResolvedValue({})
    render(<PartyPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Publish' }))
    const field = await screen.findByLabelText('Your name, as people with the link will see it')
    expect(screen.queryByText(/display_name_required/)).not.toBeInTheDocument()
    fireEvent.change(field, { target: { value: 'Andrew' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save and publish' }))
    await waitFor(() => expect(api.parties.publish).toHaveBeenCalledTimes(2))
    expect(api.auth.updateProfile).toHaveBeenCalledWith({ display_name: 'Andrew' })
    expect(await screen.findByRole('button', { name: 'Unpublish' })).toBeInTheDocument()
  })

  it('an editor is told to ask the owner', async () => {
    setup(party({ status: 'draft', link: null }), diary({ role: 'editor' }))
    ;(api.parties.publish as jest.Mock).mockRejectedValue(
      new ApiError(409, 'display_name_required', 'display_name_required', { caller_is_owner: false }),
    )
    render(<PartyPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Publish' }))
    expect(await screen.findByText(/Ask Andrew to publish this invitation/)).toBeInTheDocument()
  })

  it('a plan limit while publishing or saving shows the sentence', async () => {
    setup(party({ status: 'draft', link: null }))
    ;(api.parties.publish as jest.Mock).mockRejectedValue(new ApiError(403, 'tier_limit', 'tier_limit', { source: 'diary_read_only' }))
    render(<PartyPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Publish' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('This diary is read-only on')
  })

  it('read-only diary disables editing and publishing but not Unpublish, Cancel or Turn link off', async () => {
    setup(party(), diary({ plan: { read_only: true, plan_name: 'Free' } }))
    render(<PartyPage />)
    expect(await screen.findByRole('button', { name: 'Save details' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Unpublish' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Cancel party' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Turn link off' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Make a new link' })).toBeDisabled()
  })

  it('a new user object (after a name change) does not reload the party', async () => {
    setup(party())
    const { rerender } = render(<PartyPage />)
    await screen.findByRole('table')
    mockAuth = mockSignedIn()
    rerender(<PartyPage />)
    await new Promise((r) => setTimeout(r))
    expect(api.parties.get).toHaveBeenCalledTimes(1)
  })

  it('deleting the invitation goes back to the list', async () => {
    jest.spyOn(window, 'confirm').mockReturnValue(true)
    setup(party())
    ;(api.parties.remove as jest.Mock).mockResolvedValue(undefined)
    render(<PartyPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Delete invitation' }))
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith('/diaries/diary-1/invitations'))
  })

  it('a missing invitation says so plainly', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue(diary())
    ;(api.wishLists.list as jest.Mock).mockResolvedValue([])
    ;(api.parties.get as jest.Mock).mockRejectedValue(new ApiError(404, 'not_found', 'not_found'))
    render(<PartyPage />)
    expect(await screen.findByRole('alert')).toHaveTextContent("This invitation isn't available any more.")
  })
  it('Unpublish asks first: declining sends nothing, accepting unpublishes', async () => {
    const confirmSpy = jest.spyOn(window, 'confirm').mockReturnValue(false)
    setup(party())
    ;(api.parties.unpublish as jest.Mock).mockResolvedValue(party({ status: 'draft', link: null }))
    render(<PartyPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Unpublish' }))
    expect(confirmSpy).toHaveBeenCalledWith(
      "People with the link, and anyone who answered through it, won't be able to open it any more. Publishing again makes a new link you'll need to send again.",
    )
    expect(api.parties.unpublish).not.toHaveBeenCalled()
    confirmSpy.mockReturnValue(true)
    fireEvent.click(screen.getByRole('button', { name: 'Unpublish' }))
    await waitFor(() => expect(api.parties.unpublish).toHaveBeenCalledWith('party-1'))
  })

  it('Turn link off and Make a new link ask first on the invitation page', async () => {
    const confirmSpy = jest.spyOn(window, 'confirm').mockReturnValue(false)
    setup(party())
    ;(api.parties.linkOff as jest.Mock).mockResolvedValue(party({ link: null }))
    render(<PartyPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Turn link off' }))
    fireEvent.click(screen.getByRole('button', { name: 'Make a new link' }))
    expect(api.parties.linkOff).not.toHaveBeenCalled()
    expect(api.parties.newLink).not.toHaveBeenCalled()
    confirmSpy.mockReturnValue(true)
    fireEvent.click(screen.getByRole('button', { name: 'Turn link off' }))
    await waitFor(() => expect(api.parties.linkOff).toHaveBeenCalledWith('party-1'))
  })

  it('a cancelled party still lets a member delete their own answer', async () => {
    setup(asViewer({ cancelled: true, rsvp_open: false, place: null, note: null, coming: 0, my_rsvp: rsvp({ id: 'mine' }) }), viewerDiary())
    ;(api.parties.deleteMyRsvp as jest.Mock).mockResolvedValue(undefined)
    render(<PartyPage />)
    expect(screen.queryByRole('radio', { name: 'Yes' })).not.toBeInTheDocument()
    fireEvent.click(await screen.findByRole('button', { name: 'Delete my answer' }))
    await waitFor(() => expect(api.parties.deleteMyRsvp).toHaveBeenCalledWith('party-1'))
  })

  it('a cancelled party without an answer of theirs shows no delete button', async () => {
    setup(asViewer({ cancelled: true, rsvp_open: false, place: null, note: null, coming: 0 }), viewerDiary())
    render(<PartyPage />)
    await screen.findByText('This party is cancelled')
    expect(screen.queryByRole('button', { name: 'Delete my answer' })).not.toBeInTheDocument()
  })

  it('typed-but-unsaved details survive removing an answer and cancel/undo', async () => {
    jest.spyOn(window, 'confirm').mockReturnValue(true)
    setup(party())
    ;(api.parties.removeRsvp as jest.Mock).mockResolvedValue(undefined)
    ;(api.parties.cancel as jest.Mock).mockResolvedValue(party({ cancelled: true, rsvp_open: false }))
    ;(api.parties.uncancel as jest.Mock).mockResolvedValue(party())
    render(<PartyPage />)
    const place = await screen.findByLabelText('Place (optional)')
    fireEvent.change(place, { target: { value: 'New hall' } })
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(api.parties.get).toHaveBeenCalledTimes(2))
    expect(screen.getByLabelText('Place (optional)')).toHaveValue('New hall')
    fireEvent.click(screen.getByRole('button', { name: 'Cancel party' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Undo cancel' }))
    await waitFor(() => expect(api.parties.uncancel).toHaveBeenCalled())
    expect(await screen.findByLabelText('Place (optional)')).toHaveValue('New hall')
  })

  it('the address is its own field: shown, edited and saved beside the place (row 107)', async () => {
    setup(party({ address: '1 Lake Rd' }))
    ;(api.parties.update as jest.Mock).mockResolvedValue(party({ address: '9 Pine Rd' }))
    render(<PartyPage />)
    const address = await screen.findByLabelText('Address (optional)')
    expect(address).toHaveValue('1 Lake Rd')
    expect(screen.getByLabelText('Place (optional)')).toHaveValue('The pool')
    fireEvent.change(address, { target: { value: '  9 Pine Rd ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save details' }))
    await waitFor(() => expect(api.parties.update).toHaveBeenCalled())
    const body = (api.parties.update as jest.Mock).mock.calls[0][1]
    expect(body).toMatchObject({ place: 'The pool', address: '9 Pine Rd' })
  })

  it('an invitation made before row 107 opens with its place line and an empty address', async () => {
    setup(party({ place: 'Grandma, 4 Oak Ave', address: null }))
    render(<PartyPage />)
    expect(await screen.findByLabelText('Address (optional)')).toHaveValue('')
    expect(screen.getByLabelText('Place (optional)')).toHaveValue('Grandma, 4 Oak Ave')
  })

  it('Save details resets the form to what the server returned', async () => {
    setup(party())
    ;(api.parties.update as jest.Mock).mockResolvedValue(party({ place: 'Saved hall' }))
    render(<PartyPage />)
    fireEvent.change(await screen.findByLabelText('Place (optional)'), { target: { value: 'Typed hall' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save details' }))
    await waitFor(() => expect(screen.getByLabelText('Place (optional)')).toHaveValue('Saved hall'))
  })

  it('links to the guest photos when some are waiting', async () => {
    setup(party({ guest_photo_count: 3 }))
    render(<PartyPage />)
    const a = await screen.findByRole('link', { name: '3 photos from guests' })
    expect(a).toHaveAttribute('href', '/photo-inbox?diary=diary-1')
  })

  it('has no guest photos link when none are waiting', async () => {
    setup(party({ guest_photo_count: 0 }))
    render(<PartyPage />)
    await screen.findByText('Answers')
    expect(screen.queryByRole('link', { name: /from guests/ })).not.toBeInTheDocument()
  })
})

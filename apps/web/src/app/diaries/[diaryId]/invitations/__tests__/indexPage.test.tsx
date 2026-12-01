import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import InvitationsPage from '../page'
import { api, ApiError } from '@/lib/api'

jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return { ...actual, api: { diaries: { get: jest.fn() }, parties: { list: jest.fn(), create: jest.fn() } } }
})
jest.mock('@/lib/auth-context', () => {
  const value = { user: { id: 'u1', email: 'a@b.com' }, loading: false }
  return { useAuth: () => value }
})
const mockPush = jest.fn()
jest.mock('next/navigation', () => {
  const router = { push: (p: string) => mockPush(p), replace: jest.fn() }
  return { useRouter: () => router, useParams: () => ({ diaryId: 'diary-1' }) }
})

const SUMMARY = {
  id: 'p1', diary_id: 'diary-1', title: 'Pool party', party_date: '2026-03-14',
  start_time: '14:00:00', status: 'published', cancelled: false,
}

beforeEach(() => {
  jest.resetAllMocks()
  ;(api.diaries.get as jest.Mock).mockResolvedValue({ id: 'diary-1', name: 'Emma diary', role: 'owner', plan: { read_only: false } })
  ;(api.parties.list as jest.Mock).mockResolvedValue([SUMMARY])
})

async function fillAndMake() {
  fireEvent.click(await screen.findByRole('button', { name: 'New invitation' }))
  fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'Tea party' } })
  fireEvent.change(screen.getByLabelText('Date'), { target: { value: '2026-04-02' } })
  fireEvent.change(screen.getByLabelText('Starts'), { target: { value: '10:30' } })
  fireEvent.click(screen.getByRole('button', { name: 'Make invitation' }))
}

describe('InvitationsPage', () => {
  it('lists the invitations, linking to each, marking drafts and cancelled for managers', async () => {
    ;(api.parties.list as jest.Mock).mockResolvedValue([
      SUMMARY,
      { ...SUMMARY, id: 'p2', title: 'Tea', status: 'draft' },
      { ...SUMMARY, id: 'p3', title: 'Picnic', cancelled: true },
    ])
    render(<InvitationsPage />)
    const a = await screen.findByRole('link', { name: /Pool party/ })
    expect(a).toHaveAttribute('href', '/diaries/diary-1/invitations/p1')
    expect(a).toHaveTextContent('Sat 14 Mar · 2:00 pm · Published')
    expect(screen.getByRole('link', { name: /Tea/ })).toHaveTextContent('Draft')
    expect(screen.getByRole('link', { name: /Picnic/ })).toHaveTextContent('Cancelled')
  })

  it('viewers see no New invitation button and no status', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ id: 'diary-1', name: 'Emma diary', role: 'viewer', plan: null })
    render(<InvitationsPage />)
    const a = await screen.findByRole('link', { name: /Pool party/ })
    expect(a).not.toHaveTextContent('Published')
    expect(screen.queryByRole('button', { name: 'New invitation' })).not.toBeInTheDocument()
  })

  it('managers make an invitation and land on it', async () => {
    ;(api.parties.create as jest.Mock).mockResolvedValue({ ...SUMMARY, id: 'new1' })
    render(<InvitationsPage />)
    await fillAndMake()
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith('/diaries/diary-1/invitations/new1'))
    expect(api.parties.create).toHaveBeenCalledWith('diary-1', expect.objectContaining({
      title: 'Tea party', party_date: '2026-04-02', start_time: '10:30', end_time: null,
    }))
  })

  it('shows the plan limit as a sentence, not a code', async () => {
    ;(api.parties.create as jest.Mock).mockRejectedValue(
      new ApiError(403, 'tier_limit', 'tier_limit', { source: 'party', resets_on: '2026-12-01' }),
    )
    render(<InvitationsPage />)
    await fillAndMake()
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Free plan: 1 invitation a month. You can make another on Dec 1.',
    )
    expect(mockPush).not.toHaveBeenCalled()
  })

  it('says a bad time plainly', async () => {
    ;(api.parties.create as jest.Mock).mockRejectedValue(new ApiError(422, 'invalid_times', 'invalid_times'))
    render(<InvitationsPage />)
    await fillAndMake()
    expect(await screen.findByRole('alert')).toHaveTextContent('The end time must be after the start time.')
  })

  it('read-only diary disables New invitation', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ id: 'diary-1', name: 'Emma diary', role: 'owner', plan: { read_only: true, plan_name: 'Free' } })
    render(<InvitationsPage />)
    expect(await screen.findByRole('button', { name: 'New invitation' })).toBeDisabled()
  })
})

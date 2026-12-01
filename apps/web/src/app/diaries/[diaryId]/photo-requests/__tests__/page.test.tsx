import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import PhotoRequestsPage from '../page'
import { api, ApiError } from '@/lib/api'

jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return {
    ...actual,
    api: {
      diaries: { get: jest.fn() },
      auth: { updateProfile: jest.fn() },
      photoRequests: { list: jest.fn(), create: jest.fn(), remove: jest.fn() },
    },
  }
})
const mockRefreshUser = jest.fn()
jest.mock('@/lib/auth-context', () => {
  const value = { user: { id: 'u1', email: 'a@b.com' }, loading: false, refreshUser: () => Promise.resolve(mockRefreshUser()) }
  return { useAuth: () => value }
})
jest.mock('next/navigation', () => {
  const router = { push: jest.fn(), replace: jest.fn() }
  return { useRouter: () => router, useParams: () => ({ diaryId: 'diary-1' }) }
})

const REQ = { id: 'r1', day: '2026-03-14', expires_at: '2026-03-21T02:00:00Z', link: { token: 'tok', path: '/p/tok' } }
const diary = (over: Record<string, unknown> = {}) => ({
  id: 'diary-1', name: 'Emma diary', role: 'owner', owner_name: 'Sam', timezone: 'Pacific/Auckland',
  plan: { read_only: false, plan_name: 'Free', resets_on: '2026-12-01' }, ...over,
})

beforeEach(() => {
  jest.resetAllMocks()
  jest.useFakeTimers({ doNotFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'queueMicrotask', 'nextTick', 'setImmediate'] })
  // 2026-12-01 20:00 UTC is already 2026-12-02 in Auckland.
  jest.setSystemTime(new Date('2026-12-01T20:00:00Z'))
  ;(api.diaries.get as jest.Mock).mockResolvedValue(diary())
  ;(api.photoRequests.list as jest.Mock).mockResolvedValue([REQ])
})
afterEach(() => jest.useRealTimers())

describe('PhotoRequestsPage', () => {
  it('ask_for_photos_day_input_max_is_diary_today', async () => {
    render(<PhotoRequestsPage />)
    const input = await screen.findByLabelText('Which day?')
    expect(input).toHaveAttribute('max', '2026-12-02')
    expect(input).toHaveValue('2026-12-02')
  })

  it('ask_for_photos_shows_link_box_and_works_until', async () => {
    render(<PhotoRequestsPage />)
    expect(await screen.findByText('Works until Sat 21 Mar')).toBeInTheDocument()
    expect(screen.getByText('Sat 14 Mar')).toBeInTheDocument()
    expect(screen.getByLabelText('Link for Sat 14 Mar')).toHaveValue(`${window.location.origin}/p/tok`)
    const writeText = jest.fn().mockResolvedValue(undefined)
    Object.assign(navigator, { clipboard: { writeText } })
    fireEvent.click(screen.getByRole('button', { name: 'Copy link' }))
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/p/tok`))
  })

  it('makes a link for the chosen day', async () => {
    ;(api.photoRequests.create as jest.Mock).mockResolvedValue({ ...REQ, id: 'r2', day: '2026-03-01' })
    render(<PhotoRequestsPage />)
    fireEvent.change(await screen.findByLabelText('Which day?'), { target: { value: '2026-03-01' } })
    fireEvent.click(screen.getByRole('button', { name: 'Make link' }))
    await waitFor(() => expect(api.photoRequests.create).toHaveBeenCalledWith('diary-1', '2026-03-01'))
    expect(await screen.findByText('Sun 1 Mar')).toBeInTheDocument()
  })

  it('turn_off_asks_first', async () => {
    ;(api.photoRequests.remove as jest.Mock).mockResolvedValue(undefined)
    const confirm = jest.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
    render(<PhotoRequestsPage />)
    const off = await screen.findByRole('button', { name: 'Turn link off' })
    fireEvent.click(off)
    expect(api.photoRequests.remove).not.toHaveBeenCalled()
    fireEvent.click(off)
    expect(confirm).toHaveBeenCalledTimes(2)
    await waitFor(() => expect(api.photoRequests.remove).toHaveBeenCalledWith('r1'))
    await waitFor(() => expect(screen.queryByText('Works until Sat 21 Mar')).not.toBeInTheDocument())
  })

  it('plan_limit_note', async () => {
    ;(api.photoRequests.create as jest.Mock).mockRejectedValue(
      new ApiError(403, 'tier_limit', 'tier_limit', { source: 'photo_request', limit: 1 }),
    )
    render(<PhotoRequestsPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Make link' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Your plan keeps 1 photo request open at a time. Turn one off, or wait for one to end.',
    )
  })

  it('display_name_prompt_then_make_link', async () => {
    ;(api.photoRequests.create as jest.Mock)
      .mockRejectedValueOnce(new ApiError(409, 'display_name_required', 'display_name_required', { caller_is_owner: true }))
      .mockResolvedValueOnce({ ...REQ, id: 'r2' })
    ;(api.auth.updateProfile as jest.Mock).mockResolvedValue({})
    render(<PhotoRequestsPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Make link' }))
    fireEvent.change(await screen.findByLabelText('Your name, as people with the link will see it'), { target: { value: 'Andrew' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save and make link' }))
    await waitFor(() => expect(api.auth.updateProfile).toHaveBeenCalledWith({ display_name: 'Andrew' }))
    await waitFor(() => expect(api.photoRequests.create).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(mockRefreshUser).toHaveBeenCalled())
  })

  it('tells an editor to ask the owner when the owner has no name', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue(diary({ role: 'editor' }))
    ;(api.photoRequests.create as jest.Mock).mockRejectedValue(
      new ApiError(409, 'display_name_required', 'display_name_required', { caller_is_owner: false }),
    )
    render(<PhotoRequestsPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Make link' }))
    expect(await screen.findByText('Ask Sam to make this link. Perfect Day will ask them for their name.')).toBeInTheDocument()
  })

  it('viewers see no form', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue(diary({ role: 'viewer' }))
    render(<PhotoRequestsPage />)
    expect(await screen.findByText("You can't ask for photos on this diary.")).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Make link' })).not.toBeInTheDocument()
    expect(api.photoRequests.list).not.toHaveBeenCalled()
  })

  it('read-only diary disables Make link', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue(diary({ plan: { read_only: true, plan_name: 'Free', resets_on: '2026-12-01' } }))
    render(<PhotoRequestsPage />)
    expect(await screen.findByRole('button', { name: 'Make link' })).toBeDisabled()
  })
})

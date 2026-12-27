import { render, screen, waitFor } from '@testing-library/react'
import ShareLanding from '../[token]/ShareLanding'
import { ApiError } from '@/lib/api'

const mockReplace = jest.fn()
jest.mock('next/navigation', () => ({ useRouter: () => ({ replace: mockReplace, push: jest.fn() }) }))
let mockAuth: { user: unknown; loading: boolean }
jest.mock('@/lib/auth-context', () => ({ useAuth: () => mockAuth }))
const mockClaim = jest.fn()
jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return { ...actual, api: { photoShares: { claim: (...a: unknown[]) => mockClaim(...a) } } }
})

const open = { shared_by: 'Andrew', photo_count: 3, state: 'open' as const }

beforeEach(() => {
  jest.clearAllMocks()
  mockAuth = { user: { id: 'u1' }, loading: false }
})

const fail = (status: number, code: string) => new ApiError(status, code, code)

describe('ShareLanding', () => {
  it('signed_out_shows_name_count_and_sign_in', () => {
    mockAuth = { user: null, loading: false }
    const { container } = render(<ShareLanding token="tok" initial={open} />)
    expect(screen.getByText(
      "Andrew sent you 3 photos. To see them, please sign in. We keep children's photos private.",
    )).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/login?next=%2Fs%2Ftok')
    expect(screen.getByRole('link', { name: 'Create an account' })).toHaveAttribute('href', '/register?next=%2Fs%2Ftok')
    expect(container.querySelector('img')).toBeNull()
    expect(mockClaim).not.toHaveBeenCalled()
  })

  it('one_photo_is_singular', () => {
    mockAuth = { user: null, loading: false }
    render(<ShareLanding token="tok" initial={{ ...open, photo_count: 1 }} />)
    expect(screen.getByText(/Andrew sent you 1 photo\. To see it, please sign in\./)).toBeInTheDocument()
  })

  it('signed_out_opened_says_already_opened', () => {
    mockAuth = { user: null, loading: false }
    render(<ShareLanding token="tok" initial={{ ...open, state: 'opened' }} />)
    expect(screen.getByText('These photos were already opened.')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Sign in' })).toBeNull()
  })

  it('inactive_text', () => {
    mockAuth = { user: null, loading: false }
    render(<ShareLanding token="tok" initial={null} />)
    expect(screen.getByText("This link isn't working any more.")).toBeInTheDocument()
  })

  it('signed_in_claims_and_goes_to_the_inbox', async () => {
    mockClaim.mockResolvedValue({ received: 3, of: 3 })
    render(<ShareLanding token="tok" initial={open} />)
    await waitFor(() => expect(mockReplace).toHaveBeenCalledWith('/photo-inbox'))
    expect(mockClaim).toHaveBeenCalledWith('tok')
  })

  it('a_partial_claim_tells_the_inbox_what_arrived', async () => {
    mockClaim.mockResolvedValue({ received: 2, of: 3 })
    render(<ShareLanding token="tok" initial={open} />)
    await waitFor(() => expect(mockReplace).toHaveBeenCalledWith('/photo-inbox?got=2&of=3'))
  })

  it('already_yours_goes_to_the_inbox', async () => {
    mockClaim.mockRejectedValue(fail(409, 'already_yours'))
    render(<ShareLanding token="tok" initial={{ ...open, state: 'opened' }} />)
    await waitFor(() => expect(mockReplace).toHaveBeenCalledWith('/photo-inbox'))
  })

  it.each([
    ['already_opened', 409, 'These photos were already opened.'],
    ['own_link', 409, 'This is your link. Send it to the person you want to have these photos.'],
    ['link_inactive', 404, "This link isn't working any more."],
    ['nothing_left', 409, "These photos aren't available any more."],
    ['box_full', 409, 'Your photo inbox is full. Add or delete some photos first.'],
  ])('signed in, %s shows its words', async (code, status, text) => {
    mockClaim.mockRejectedValue(fail(status, code))
    render(<ShareLanding token="tok" initial={open} />)
    expect(await screen.findByText(text)).toBeInTheDocument()
    expect(mockReplace).not.toHaveBeenCalled()
  })

  it('a_full_box_offers_the_way_to_it', async () => {
    mockClaim.mockRejectedValue(fail(409, 'box_full'))
    render(<ShareLanding token="tok" initial={open} />)
    expect(await screen.findByRole('link', { name: 'Open your photo inbox' })).toHaveAttribute('href', '/photo-inbox')
  })

  it('full_photo_storage_says_the_link_still_works', async () => {
    mockClaim.mockRejectedValue(fail(403, 'tier_limit'))
    render(<ShareLanding token="tok" initial={open} />)
    expect(await screen.findByText(/doesn't have room for these photos.*open this link again/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open your photos' })).toHaveAttribute('href', '/photos')
  })
})

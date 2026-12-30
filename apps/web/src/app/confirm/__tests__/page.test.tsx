import { act, render, screen, waitFor } from '@testing-library/react'
import ConfirmPage from '../[token]/page'
import { ApiError } from '@/lib/api'

const mockReplace = jest.fn()
let mockSearch = ''
jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace: mockReplace }),
  useParams: () => ({ token: 'secret-tok' }),
  useSearchParams: () => new URLSearchParams(mockSearch),
}))
const mockRefresh = jest.fn()
let mockUser: Record<string, unknown> | null = null
jest.mock('@/lib/auth-context', () => ({
  useAuth: () => ({ user: mockUser, loading: false, refreshUser: mockRefresh }),
}))
const mockConfirm = jest.fn()
jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return { ...actual, api: { auth: { confirmEmail: (...a: unknown[]) => mockConfirm(...a) } } }
})

beforeEach(() => {
  jest.clearAllMocks()
  mockSearch = ''
  mockUser = null
  mockRefresh.mockResolvedValue(undefined)
})

describe('ConfirmPage', () => {
  it('confirms once and says so', async () => {
    mockConfirm.mockResolvedValue({ email_verified: true })
    render(<ConfirmPage />)
    expect(await screen.findByText('Email confirmed.')).toBeInTheDocument()
    expect(mockConfirm).toHaveBeenCalledTimes(1)
    expect(mockConfirm).toHaveBeenCalledWith('secret-tok')
    expect(mockReplace).not.toHaveBeenCalled()
    expect(screen.getByRole('link', { name: 'Continue' })).toHaveAttribute('href', '/')
  })

  it('goes back to the invite it came from', async () => {
    mockSearch = 'next=/invite/abc_-1'
    mockConfirm.mockResolvedValue({ email_verified: true })
    render(<ConfirmPage />)
    await waitFor(() => expect(mockReplace).toHaveBeenCalledWith('/invite/abc_-1'))
  })

  it('someone who left by the logo is not pulled to the invite (row 157)', async () => {
    mockSearch = 'next=/invite/abc_-1'
    let answer: (v: unknown) => void = () => {}
    mockConfirm.mockReturnValue(new Promise((r) => { answer = r }))
    const { unmount } = render(<ConfirmPage />)
    unmount()
    await act(async () => answer({ email_verified: true }))
    expect(mockRefresh).toHaveBeenCalled() // the account is still looked at again
    expect(mockReplace).not.toHaveBeenCalled()
  })

  it.each(['https://evil.example/invite/x', '//evil.example', '/profile', '/invite/x/../../profile', '/invite/x?y=1'])(
    'ignores next=%s',
    async (next) => {
      mockSearch = `next=${encodeURIComponent(next)}`
      mockConfirm.mockResolvedValue({ email_verified: true })
      render(<ConfirmPage />)
      await screen.findByText('Email confirmed.')
      expect(mockReplace).not.toHaveBeenCalled()
      expect(screen.getByRole('link', { name: 'Continue' })).toHaveAttribute('href', '/')
    },
  )

  it('a used or expired link', async () => {
    mockConfirm.mockRejectedValue(new ApiError(400, 'token_invalid', 'token_invalid'))
    render(<ConfirmPage />)
    expect(await screen.findByText('This link has already been used or has expired.')).toBeInTheDocument()
    expect(mockReplace).not.toHaveBeenCalled()
    expect(mockRefresh).not.toHaveBeenCalled() // signed out: nobody to look at
  })

  describe('a used link, signed in (final review 3)', () => {
    const unconfirmed = { id: 'u1', email: 'a@b.com', email_verified: false }

    it('already confirmed (the link opened twice, or in another tab): a success, back to the invite', async () => {
      mockSearch = 'next=/invite/abc_-1'
      mockUser = unconfirmed
      mockRefresh.mockImplementation(async () => {
        mockUser = { ...unconfirmed, email_verified: true }
      })
      mockConfirm.mockRejectedValue(new ApiError(400, 'token_invalid', 'token_invalid'))
      render(<ConfirmPage />)
      expect(await screen.findByText('Email confirmed.')).toBeInTheDocument()
      expect(mockRefresh).toHaveBeenCalledTimes(1)
      await waitFor(() => expect(mockReplace).toHaveBeenCalledWith('/invite/abc_-1'))
      expect(screen.queryByText(/already been used/)).not.toBeInTheDocument()
    })

    it('already confirmed, no invite: says so and offers Continue home', async () => {
      mockUser = unconfirmed
      mockRefresh.mockImplementation(async () => {
        mockUser = { ...unconfirmed, email_verified: true }
      })
      mockConfirm.mockRejectedValue(new ApiError(400, 'token_invalid', 'token_invalid'))
      render(<ConfirmPage />)
      expect(await screen.findByText('Email confirmed.')).toBeInTheDocument()
      expect(screen.getByRole('link', { name: 'Continue' })).toHaveAttribute('href', '/')
      expect(mockReplace).not.toHaveBeenCalled()
    })

    it('still unconfirmed: the link really is used or expired', async () => {
      mockUser = unconfirmed
      mockConfirm.mockRejectedValue(new ApiError(400, 'token_invalid', 'token_invalid'))
      render(<ConfirmPage />)
      expect(await screen.findByText('This link has already been used or has expired.')).toBeInTheDocument()
      expect(mockRefresh).toHaveBeenCalledTimes(1)
      expect(mockReplace).not.toHaveBeenCalled()
    })
  })
})

import { render, screen, waitFor } from '@testing-library/react'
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
jest.mock('@/lib/auth-context', () => ({ useAuth: () => ({ refreshUser: mockRefresh }) }))
const mockConfirm = jest.fn()
jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return { ...actual, api: { auth: { confirmEmail: (...a: unknown[]) => mockConfirm(...a) } } }
})

beforeEach(() => {
  jest.clearAllMocks()
  mockSearch = ''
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
  })
})

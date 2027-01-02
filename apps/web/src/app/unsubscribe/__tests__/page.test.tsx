import { render, screen, fireEvent } from '@testing-library/react'
import UnsubscribePage from '../page'
import { ApiError } from '@/lib/api'

jest.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(mockQuery),
}))
let mockQuery = 'u=user-1&t=sig'
const mockUnsub = jest.fn()
jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return { ...actual, api: { auth: { unsubscribeRoundup: (...a: unknown[]) => mockUnsub(...a) } } }
})

beforeEach(() => {
  jest.clearAllMocks()
  mockQuery = 'u=user-1&t=sig'
})

describe('UnsubscribePage', () => {
  it('makes no request just from being opened', () => {
    render(<UnsubscribePage />)
    expect(screen.getByRole('button', { name: 'Turn off the weekly round-up' })).toBeInTheDocument()
    expect(mockUnsub).not.toHaveBeenCalled()
  })

  it('turns it off only when the button is pressed', async () => {
    mockUnsub.mockResolvedValue(undefined)
    render(<UnsubscribePage />)
    fireEvent.click(screen.getByRole('button', { name: 'Turn off the weekly round-up' }))
    expect(
      await screen.findByText("You won't get the weekly round-up any more. You can turn it back on in Profile."),
    ).toBeInTheDocument()
    expect(mockUnsub).toHaveBeenCalledWith('user-1', 'sig', undefined)
  })

  it('from the email before an entry shares itself, turns only that one off (row 169)', async () => {
    mockQuery += '&k=share'
    mockUnsub.mockResolvedValue(undefined)
    render(<UnsubscribePage />)
    expect(screen.getByText('Stop the emails before an entry shares itself?')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Turn off these emails' }))
    expect(
      await screen.findByText("You won't get an email before an entry shares itself any more. You can turn it back on in Profile."),
    ).toBeInTheDocument()
    expect(mockUnsub).toHaveBeenCalledWith('user-1', 'sig', 'share')
  })

  it('a bad link says so and points to Profile', async () => {
    mockUnsub.mockRejectedValue(new ApiError(400, 'token_invalid', 'token_invalid'))
    render(<UnsubscribePage />)
    fireEvent.click(screen.getByRole('button', { name: 'Turn off the weekly round-up' }))
    expect(await screen.findByText(/This link doesn't work/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Profile' })).toHaveAttribute('href', '/profile')
  })
})

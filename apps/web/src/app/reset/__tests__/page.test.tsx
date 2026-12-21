import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import ResetPage from '../[token]/page'
import { ApiError } from '@/lib/api'

const mockReplace = jest.fn()
jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace: mockReplace }),
  useParams: () => ({ token: 'secret-tok' }),
}))
const mockReset = jest.fn()
jest.mock('@/lib/auth-context', () => ({ useAuth: () => ({ resetPassword: mockReset }) }))

beforeEach(() => jest.clearAllMocks())

function submit(pw = 'newpassword1') {
  fireEvent.change(screen.getByLabelText('New password'), { target: { value: pw } })
  fireEvent.click(screen.getByRole('button', { name: 'Save password' }))
}

describe('ResetPage', () => {
  it('sets the password and goes home signed in', async () => {
    mockReset.mockResolvedValue(undefined)
    render(<ResetPage />)
    submit()
    await waitFor(() => expect(mockReplace).toHaveBeenCalledWith('/'))
    expect(mockReset).toHaveBeenCalledWith('secret-tok', 'newpassword1')
  })

  it('a used or expired link', async () => {
    mockReset.mockRejectedValue(new ApiError(400, 'token_invalid', 'token_invalid'))
    render(<ResetPage />)
    submit()
    expect(await screen.findByText('This link has already been used or has expired.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Send a new link' })).toHaveAttribute('href', '/forgot')
  })

  it('shows the password rule the way sign-up does', async () => {
    mockReset.mockRejectedValue(new ApiError(422, 'validation_error', 'validation_error'))
    render(<ResetPage />)
    submit('short')
    expect(await screen.findByText(/use a password of at least 8 characters/)).toBeInTheDocument()
    expect(mockReplace).not.toHaveBeenCalled()
  })
})

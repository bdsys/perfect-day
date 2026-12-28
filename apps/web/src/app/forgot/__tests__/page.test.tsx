import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import ForgotPage from '../page'
import { ApiError } from '@/lib/api'

const mockForgot = jest.fn()
jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return { ...actual, api: { auth: { forgotPassword: (...a: unknown[]) => mockForgot(...a) } } }
})

beforeEach(() => jest.clearAllMocks())

function submit() {
  fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@b.com' } })
  fireEvent.click(screen.getByRole('button', { name: 'Send the link' }))
}

describe('ForgotPage', () => {
  it('gives the same answer after sending', async () => {
    mockForgot.mockResolvedValue(undefined)
    render(<ForgotPage />)
    submit()
    expect(
      await screen.findByText("If there's an account for that address, we've sent a link. Read the email for details."),
    ).toBeInTheDocument()
    expect(mockForgot).toHaveBeenCalledWith('a@b.com')
  })

  it('says to wait when limited', async () => {
    mockForgot.mockRejectedValue(new ApiError(429, 'x'))
    render(<ForgotPage />)
    submit()
    await waitFor(() => expect(screen.getByText(/Too many attempts/)).toBeInTheDocument())
  })
})

import { act, fireEvent, render, screen } from '@testing-library/react'
import ContactPage from '../page'
import { api, ApiError } from '@/lib/api'

jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return { ...actual, api: { developerMessages: { send: jest.fn() } } }
})
let mockUser: Record<string, unknown> | null
let mockLoading = false
jest.mock('@/lib/auth-context', () => ({
  useAuth: () => ({ user: mockUser, loading: mockLoading }),
}))
const mockReplace = jest.fn()
jest.mock('next/navigation', () => ({ useRouter: () => ({ push: jest.fn(), replace: mockReplace }) }))
jest.mock('@/components/AppHeader', () => ({ __esModule: true, default: () => null }))

const send = (api as unknown as { developerMessages: { send: jest.Mock } }).developerMessages.send

beforeEach(() => {
  jest.clearAllMocks()
  mockUser = { id: 'u1', email: 'pat@example.com' }
  mockLoading = false
  send.mockResolvedValue({ id: 'm1', created_at: '2026-12-15T00:00:00Z' })
})

function messageBox() {
  return screen.getByRole('textbox', { name: 'Message' })
}
function emailBox() {
  return screen.getByRole('textbox', { name: 'Your email for our reply' })
}

describe('Contact the developers (row 111)', () => {
  it('sends a signed-out visitor to sign in, then back here', () => {
    mockUser = null
    render(<ContactPage />)
    expect(mockReplace).toHaveBeenCalledWith('/login?next=%2Fcontact')
  })

  it('fills in the account email, which can be changed, and says what it is for', () => {
    render(<ContactPage />)
    expect(emailBox()).toHaveValue('pat@example.com')
    fireEvent.change(emailBox(), { target: { value: 'other@example.org' } })
    expect(emailBox()).toHaveValue('other@example.org')
    expect(screen.getByText('We use this email only to reply to this message.')).toBeInTheDocument()
  })

  it('says what we will see with the message (row 123)', () => {
    render(<ContactPage />)
    expect(
      screen.getByText(
        "We'll see your account details, browser, country and IP address with this message, to help us fix problems.",
      ),
    ).toBeInTheDocument()
  })

  it('cannot send an empty or blank message', () => {
    render(<ContactPage />)
    const button = screen.getByRole('button', { name: 'Send' })
    expect(button).toBeDisabled()
    fireEvent.change(messageBox(), { target: { value: '   ' } })
    expect(button).toBeDisabled()
  })

  it('sends the trimmed message and the email, then confirms and clears the box', async () => {
    render(<ContactPage />)
    fireEvent.change(messageBox(), { target: { value: '  Hello there  ' } })
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    })
    expect(send).toHaveBeenCalledWith('Hello there', 'pat@example.com')
    expect(screen.getByText("Sent. We'll reply by email from pd@bdsys.net.")).toBeInTheDocument()
    expect(messageBox()).toHaveValue('')
  })

  it('says when the day’s limit is reached', async () => {
    send.mockRejectedValue(new ApiError(429, 'Too many', 'too_many_messages'))
    render(<ContactPage />)
    fireEvent.change(messageBox(), { target: { value: 'Hi' } })
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    })
    expect(screen.getByText("You've sent 3 messages today. Please try again tomorrow.")).toBeInTheDocument()
    expect(messageBox()).toHaveValue('Hi')
  })

  it('keeps the text when sending fails', async () => {
    send.mockRejectedValue(new ApiError(500, 'boom'))
    render(<ContactPage />)
    fireEvent.change(messageBox(), { target: { value: 'Keep me' } })
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    })
    expect(screen.getByText("Couldn't send. Please try again.")).toBeInTheDocument()
    expect(messageBox()).toHaveValue('Keep me')
  })

  it('caps the message at 5,000 characters and counts down near the end', () => {
    render(<ContactPage />)
    expect(messageBox()).toHaveAttribute('maxLength', '5000')
    expect(screen.queryByText(/characters left/)).toBeNull()
    fireEvent.change(messageBox(), { target: { value: 'x'.repeat(4600) } })
    expect(screen.getByText('400 characters left')).toBeInTheDocument()
  })
})

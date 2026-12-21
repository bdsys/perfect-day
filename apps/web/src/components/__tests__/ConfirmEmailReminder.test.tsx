import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import ConfirmEmailReminder from '../ConfirmEmailReminder'

let mockUser: Record<string, unknown> | null
jest.mock('@/lib/auth-context', () => ({ useAuth: () => ({ user: mockUser }) }))
const mockSend = jest.fn()
jest.mock('@/lib/api', () => ({ api: { auth: { sendConfirmEmail: (...a: unknown[]) => mockSend(...a) } } }))

beforeEach(() => {
  jest.clearAllMocks()
  sessionStorage.clear()
  mockUser = { id: 'u1', email: 'andrew@example.com', email_verified: false, confirm_pending: true }
  mockSend.mockResolvedValue(undefined)
})

describe('ConfirmEmailReminder', () => {
  it('names the masked address and sends again', async () => {
    render(<ConfirmEmailReminder />)
    expect(screen.getByText(/Confirm your email: we sent a link to a•••@example\.com\./)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Send it again' }))
    await waitFor(() => expect(mockSend).toHaveBeenCalledTimes(1))
    expect(await screen.findByText('Sent.')).toBeInTheDocument()
  })

  it('is absent for confirmed and Google accounts', () => {
    mockUser = { id: 'u1', email: 'a@b.com', email_verified: true }
    const { container } = render(<ConfirmEmailReminder />)
    expect(container).toBeEmptyDOMElement()
  })

  it('is absent when no link was sent (R23): an account from before row 127', () => {
    mockUser = { id: 'u1', email: 'a@b.com', email_verified: false, confirm_pending: false }
    const { container } = render(<ConfirmEmailReminder />)
    expect(container).toBeEmptyDOMElement()
  })

  it('is absent when signed out', () => {
    mockUser = null
    const { container } = render(<ConfirmEmailReminder />)
    expect(container).toBeEmptyDOMElement()
  })

  it('stays hidden for the session once dismissed, and shows again in a new one', () => {
    const first = render(<ConfirmEmailReminder />)
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
    expect(first.container).toBeEmptyDOMElement()
    first.unmount()
    expect(render(<ConfirmEmailReminder />).container).toBeEmptyDOMElement()
    sessionStorage.clear() // the next visit
    render(<ConfirmEmailReminder />)
    expect(screen.getByText(/Confirm your email/)).toBeInTheDocument()
  })

  it('says to try later when the send is refused', async () => {
    mockSend.mockRejectedValue(new Error('429'))
    render(<ConfirmEmailReminder />)
    fireEvent.click(screen.getByRole('button', { name: 'Send it again' }))
    expect(await screen.findByText(/Try again in a little while/)).toBeInTheDocument()
  })
})

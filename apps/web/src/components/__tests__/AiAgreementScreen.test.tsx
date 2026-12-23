import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import AiAgreementScreen from '../AiAgreementScreen'
import { api } from '@/lib/api'
import { navigateTo } from '@/lib/navigate'

const mockRefreshUser = jest.fn()
const mockLogout = jest.fn()

jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: { auth: { agreeToAi: jest.fn() } },
}))
jest.mock('@/lib/auth-context', () => ({
  useAuth: () => ({ refreshUser: mockRefreshUser, logout: mockLogout }),
}))
jest.mock('@/lib/navigate', () => ({ navigateTo: jest.fn() }))

const agree = api.auth.agreeToAi as jest.Mock

beforeEach(() => {
  agree.mockReset()
  mockRefreshUser.mockReset().mockResolvedValue(undefined)
  mockLogout.mockReset().mockResolvedValue(undefined)
})

const button = () => screen.getByRole('button', { name: 'I agree' })

describe('AiAgreementScreen (row 112)', () => {
  it('shows the agreement, linked to What we do with AI', () => {
    render(<AiAgreementScreen />)
    expect(screen.getByText(/They are never sent my photos/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'What we do with AI' })).toHaveAttribute('href', '/ai')
  })

  it('covers the terms and the privacy policy with the same box (row 35)', () => {
    render(<AiAgreementScreen />)
    expect(screen.getAllByRole('checkbox')).toHaveLength(1)
    expect(screen.getByRole('link', { name: 'Terms of service' })).toHaveAttribute('href', '/terms')
    expect(screen.getByRole('link', { name: 'Privacy policy' })).toHaveAttribute('href', '/privacy')
  })

  it('someone who would rather not agree can delete the account or ask first', () => {
    render(<AiAgreementScreen />)
    expect(screen.getByRole('link', { name: 'delete your account' })).toHaveAttribute('href', '/profile')
    expect(screen.getByRole('link', { name: 'ask us a question' })).toHaveAttribute('href', '/contact')
  })

  it('"I agree" stays off until the box is ticked', () => {
    render(<AiAgreementScreen />)
    expect(button()).toBeDisabled()
    fireEvent.click(screen.getByRole('checkbox'))
    expect(button()).toBeEnabled()
  })

  it('agreeing saves it, then re-reads the account', async () => {
    agree.mockResolvedValue({})
    render(<AiAgreementScreen />)
    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(button())
    await waitFor(() => expect(mockRefreshUser).toHaveBeenCalled())
    expect(agree).toHaveBeenCalledTimes(1)
  })

  it('a failure says so and lets you try again', async () => {
    agree.mockRejectedValue(new TypeError('Failed to fetch'))
    render(<AiAgreementScreen />)
    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(button())
    expect(await screen.findByRole('alert')).toHaveTextContent("Couldn't save. Please try again.")
    expect(button()).toBeEnabled()
    expect(mockRefreshUser).not.toHaveBeenCalled()
  })

  it('Sign out signs out and goes to sign-in', async () => {
    render(<AiAgreementScreen />)
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }))
    await waitFor(() => expect(navigateTo).toHaveBeenCalledWith('/login'))
    expect(mockLogout).toHaveBeenCalled()
  })
})

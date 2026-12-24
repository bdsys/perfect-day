import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import RestorePage from '../[token]/page'
import { ApiError, api } from '@/lib/api'

jest.mock('next/navigation', () => ({ useParams: () => ({ token: 'secret-tok' }) }))
jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: { auth: { restoreByLink: jest.fn() } },
}))
const restoreByLink = api.auth.restoreByLink as jest.Mock

beforeEach(() => jest.clearAllMocks())

const press = () => fireEvent.click(screen.getByRole('button', { name: 'Restore my account' }))

describe('RestorePage (row 49)', () => {
  it('opening the link restores nothing: mail scanners open links too', () => {
    render(<RestorePage />)
    expect(screen.getByRole('heading', { name: 'Restore your account?' })).toBeInTheDocument()
    expect(restoreByLink).not.toHaveBeenCalled()
  })

  it('the button restores, then asks the person to sign in', async () => {
    restoreByLink.mockResolvedValue(undefined)
    render(<RestorePage />)
    press()
    expect(await screen.findByText('Your account is restored.')).toBeInTheDocument()
    expect(restoreByLink).toHaveBeenCalledWith('secret-tok')
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/login')
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('a used or expired link says so and points at signing in', async () => {
    restoreByLink.mockRejectedValue(new ApiError(400, 'token_invalid', 'token_invalid'))
    render(<RestorePage />)
    press()
    expect(await screen.findByText('This link has already been used or has expired.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/login')
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('any other failure can be tried again', async () => {
    restoreByLink.mockRejectedValue(new Error('network'))
    render(<RestorePage />)
    press()
    expect(await screen.findByText("Couldn't restore your account. Try again.")).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Restore my account' })).toBeEnabled())
  })
})

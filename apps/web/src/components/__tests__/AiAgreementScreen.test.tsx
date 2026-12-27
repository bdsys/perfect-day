import type { ComponentProps } from 'react'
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

const show = (props: Partial<ComponentProps<typeof AiAgreementScreen>> = {}) =>
  render(<AiAgreementScreen version={1} changes={[]} {...props} />)
const button = () => screen.getByRole('button', { name: 'I agree' })

describe('AiAgreementScreen (row 112)', () => {
  it('shows the agreement, linked to What we do with AI', () => {
    show()
    expect(screen.getByText(/They are never sent my photos/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'What we do with AI' })).toHaveAttribute('href', '/ai')
  })

  it('covers the terms and the privacy policy with the same box (row 35)', () => {
    show()
    expect(screen.getAllByRole('checkbox')).toHaveLength(1)
    expect(screen.getByRole('link', { name: 'Terms of service' })).toHaveAttribute('href', '/terms')
    expect(screen.getByRole('link', { name: 'Privacy policy' })).toHaveAttribute('href', '/privacy')
  })

  it('someone who would rather not agree can delete the account or ask first', () => {
    show()
    expect(screen.getByRole('link', { name: 'delete your account' })).toHaveAttribute('href', '/profile')
    expect(screen.getByRole('link', { name: 'ask us a question' })).toHaveAttribute('href', '/contact')
  })

  it('"I agree" stays off until the box is ticked', () => {
    show()
    expect(button()).toBeDisabled()
    fireEvent.click(screen.getByRole('checkbox'))
    expect(button()).toBeEnabled()
  })

  it('agreeing saves it, then re-reads the account', async () => {
    agree.mockResolvedValue({})
    show()
    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(button())
    await waitFor(() => expect(mockRefreshUser).toHaveBeenCalled())
    expect(agree).toHaveBeenCalledTimes(1)
  })

  it('a failure says so and lets you try again', async () => {
    agree.mockRejectedValue(new TypeError('Failed to fetch'))
    show()
    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(button())
    expect(await screen.findByRole('alert')).toHaveTextContent("Couldn't save. Please try again.")
    expect(button()).toBeEnabled()
    expect(mockRefreshUser).not.toHaveBeenCalled()
  })

  it('Sign out signs out and goes to sign-in', async () => {
    show()
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }))
    await waitFor(() => expect(navigateTo).toHaveBeenCalledWith('/login'))
    expect(mockLogout).toHaveBeenCalled()
  })

  it('accepts what it showed, not whatever is newest by then (row 133)', async () => {
    agree.mockResolvedValue({})
    show({ version: 4, changes: ['Change 4.'] })
    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(button())
    await waitFor(() => expect(agree).toHaveBeenCalledWith(4))
  })

  it('someone who never agreed sees "Before you start", and nothing about changes', () => {
    show()
    expect(screen.getByRole('heading', { name: 'Before you start' })).toBeInTheDocument()
    expect(screen.queryByText(/since you last agreed/)).toBeNull()
    expect(screen.queryByRole('list')).toBeNull()
  })

  it('someone who missed several sees each one, and agrees once', () => {
    show({ version: 3, changes: ['One.', 'Two.', 'Three.'] })
    expect(screen.getByRole('heading', { name: 'Before you go on' })).toBeInTheDocument()
    expect(screen.getByText('What’s new since you last agreed:')).toBeInTheDocument()
    expect(screen.getAllByRole('listitem').map((li) => li.textContent)).toEqual(['One.', 'Two.', 'Three.'])
    expect(screen.getAllByRole('checkbox')).toHaveLength(1)
  })

  it('over a page that waits: says so, takes the focus, and its links leave that page alone', () => {
    show({ changes: ['One.'], keptPage: true })
    expect(screen.getByText(/Anything you were writing is still here/)).toBeInTheDocument()
    expect(screen.getByRole('heading')).toHaveFocus()
    const links = screen.getAllByRole('link')
    expect(links.length).toBeGreaterThanOrEqual(5)
    for (const l of links) expect(l).toHaveAttribute('target', '_blank')
  })

  it('in place of a page: its links open here', () => {
    show({ changes: ['One.'] })
    expect(screen.queryByText(/Anything you were writing/)).toBeNull()
    for (const l of screen.getAllByRole('link')) expect(l).not.toHaveAttribute('target')
  })
})

import { act, fireEvent, render, screen } from '@testing-library/react'
import GuestTheme from '../GuestTheme'
import PublicLayout from '@/app/p/layout'
import { getTheme, setTheme } from '@/lib/theme'

let mockAuth: { user: { id: string } | null; loading: boolean }
jest.mock('@/lib/auth-context', () => ({ useAuth: () => mockAuth }))

beforeEach(() => {
  mockAuth = { user: null, loading: false }
  act(() => setTheme('system'))
  global.fetch = jest.fn()
})

it('lets a guest choose, for this browser only', () => {
  render(<GuestTheme />)
  expect(screen.getByRole('radiogroup', { name: 'Appearance' })).toBeInTheDocument()
  expect(screen.getByLabelText('Match my device')).toBeChecked()
  fireEvent.click(screen.getByLabelText('Dark'))
  expect(document.documentElement.getAttribute('data-theme')).toBe('dark')
  expect(localStorage.getItem('pd-theme')).toBe('dark')
  expect(screen.getByLabelText('Dark')).toBeChecked()
  expect(global.fetch).not.toHaveBeenCalled()
  expect(document.cookie).toBe('')
})

it('shows the choice made on an earlier visit', () => {
  act(() => setTheme('light'))
  render(<GuestTheme />)
  expect(screen.getByLabelText('Light')).toBeChecked()
  expect(getTheme()).toBe('light')
})

it('is hidden for a signed-in visitor, whose account choice applies', () => {
  mockAuth = { user: { id: 'u1' }, loading: false }
  expect(render(<GuestTheme />).container).toBeEmptyDOMElement()
})

it('is hidden until it is known whether the visitor is signed in', () => {
  mockAuth = { user: null, loading: true }
  expect(render(<GuestTheme />).container).toBeEmptyDOMElement()
})

it('sits below every guest page', () => {
  render(<PublicLayout><main>the page</main></PublicLayout>)
  const page = screen.getByText('the page')
  const control = screen.getByRole('radiogroup', { name: 'Appearance' })
  expect(page.compareDocumentPosition(control) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
})

import { render, screen, fireEvent } from '@testing-library/react'
import AppHeader from '@/components/AppHeader'
import { navigateTo } from '@/lib/navigate'

const logout = jest.fn().mockResolvedValue(undefined)
let mockAuth: Record<string, unknown>

jest.mock('@/components/Bell', () => ({ Bell: () => <span>the bell</span> }))

let mockFeed: Record<string, unknown>

jest.mock('@/lib/auth-context', () => ({ useAuth: () => mockAuth }))
jest.mock('@/lib/feed-summary', () => ({ useFeedSummary: () => mockFeed }))
jest.mock('@/lib/navigate', () => ({ navigateTo: jest.fn() }))

function feed(new_entries: number | null, pathname = '/diaries') {
  mockFeed = {
    summary: new_entries === null ? null : { new_entries, home: '/diaries', own_diaries: [] },
    failed: new_entries === null,
    pathname,
  }
}

beforeEach(() => {
  feed(0)
  logout.mockClear()
  ;(navigateTo as jest.Mock).mockClear()
  mockAuth = {
    user: { id: 'u1', email: 'andrew@example.com', avatar: { kind: 'initial' } },
    avatarUrl: null,
    logout,
  }
})

it('has the bell for someone signed in only (row 122)', () => {
  const { unmount } = render(<AppHeader />)
  expect(screen.getByText('the bell')).toBeInTheDocument()
  unmount()
  mockAuth = { user: null, logout }
  render(<AppHeader />)
  expect(screen.queryByText('the bell')).toBeNull()
})

it('shows the back link and the brand', () => {
  render(<AppHeader back={{ href: '/diaries', label: '← Diaries' }} />)
  expect(screen.getByRole('link', { name: 'Perfect Day' })).toHaveAttribute('href', '/')
  expect(screen.getByRole('link', { name: '← Diaries' })).toHaveAttribute('href', '/diaries')
})

it('renders with partial auth objects', () => {
  mockAuth = { user: { id: 'u1' }, logout }
  render(<AppHeader />)
  expect(screen.getByRole('button', { name: 'Account menu' })).toHaveTextContent('?')
})

it('has no avatar button without a user', () => {
  mockAuth = { user: null, logout }
  render(<AppHeader />)
  expect(screen.getByRole('link', { name: 'Perfect Day' })).toBeInTheDocument()
  expect(screen.queryByRole('button')).toBeNull()
})

it('menu opens, Escape closes and refocuses the button', () => {
  render(<AppHeader />)
  const btn = screen.getByRole('button', { name: 'Account menu' })
  expect(btn).toHaveAttribute('aria-haspopup', 'menu')
  expect(screen.queryByRole('menu')).toBeNull()
  fireEvent.click(btn)
  expect(screen.getByRole('menu')).toBeInTheDocument()
  expect(screen.getByRole('menuitem', { name: 'Profile' })).toHaveAttribute('href', '/profile')
  fireEvent.keyDown(document, { key: 'Escape' })
  expect(screen.queryByRole('menu')).toBeNull()
  expect(btn).toHaveFocus()
})

it('arrow keys move between the items', () => {
  render(<AppHeader />)
  fireEvent.click(screen.getByRole('button', { name: 'Account menu' }))
  const profile = screen.getByRole('menuitem', { name: 'Profile' })
  const shared = screen.getByRole('menuitem', { name: 'Photo inbox' })
  const signOut = screen.getByRole('menuitem', { name: 'Sign out' })
  expect(profile).toHaveFocus()
  fireEvent.keyDown(profile, { key: 'ArrowDown' })
  expect(shared).toHaveFocus()
  fireEvent.keyDown(shared, { key: 'ArrowDown' })
  expect(signOut).toHaveFocus()
  fireEvent.keyDown(signOut, { key: 'ArrowDown' })
  expect(profile).toHaveFocus()
  fireEvent.keyDown(profile, { key: 'ArrowUp' })
  expect(signOut).toHaveFocus()
})

it('outside click closes; aria-expanded tracks it', () => {
  render(<AppHeader />)
  const btn = screen.getByRole('button', { name: 'Account menu' })
  expect(btn).toHaveAttribute('aria-expanded', 'false')
  fireEvent.click(btn)
  expect(btn).toHaveAttribute('aria-expanded', 'true')
  fireEvent.mouseDown(document.body)
  expect(screen.queryByRole('menu')).toBeNull()
  expect(btn).toHaveAttribute('aria-expanded', 'false')
})

it('Sign out logs out and goes to /login', async () => {
  render(<AppHeader />)
  fireEvent.click(screen.getByRole('button', { name: 'Account menu' }))
  fireEvent.click(screen.getByRole('menuitem', { name: 'Sign out' }))
  await Promise.resolve()
  await Promise.resolve()
  expect(logout).toHaveBeenCalled()
  expect(navigateTo).toHaveBeenCalledWith('/login')
})

it('has the photo inbox (row 126)', () => {
  render(<AppHeader />)
  fireEvent.click(screen.getByRole('button', { name: 'Account menu' }))
  const shared = screen.getByRole('menuitem', { name: 'Photo inbox' })
  expect(shared).toHaveAttribute('href', '/photo-inbox')
  const profile = screen.getByRole('menuitem', { name: 'Profile' })
  fireEvent.keyDown(profile, { key: 'ArrowDown' })
  expect(shared).toHaveFocus()
})

it('Feed and Diaries are in the header, with no count when nothing is new', () => {
  render(<AppHeader />)
  const link = screen.getByRole('link', { name: 'Feed' })
  expect(link).toHaveAttribute('href', '/feed')
  expect(link).toHaveTextContent(/^Feed$/)
  expect(screen.getByRole('link', { name: 'Diaries' })).toHaveAttribute('href', '/diaries')
})

it.each([
  [3, '3'],
  [9, '9'],
  [12, '9+'],
])('%i new entries show as %s', (n, shown) => {
  feed(n)
  render(<AppHeader />)
  expect(screen.getByRole('link', { name: `Feed, ${n} new` })).toHaveTextContent(`Feed${shown}`)
})

it('still works, without a count, when the count could not be loaded', () => {
  feed(null)
  render(<AppHeader />)
  expect(screen.getByRole('link', { name: 'Feed' })).toHaveTextContent(/^Feed$/)
})

it.each([
  ['/feed', 'Feed'],
  ['/diaries', 'Diaries'],
  ['/diaries/d1/settings', 'Diaries'],
  ['/entries/e1', 'Diaries'],
  ['/rules/r1', 'Diaries'],
  ['/profile', null],
])('on %s the current link is %s', (pathname, current) => {
  feed(0, pathname)
  render(<AppHeader />)
  for (const name of ['Feed', 'Diaries']) {
    const link = screen.getByRole('link', { name })
    if (name === current) expect(link).toHaveAttribute('aria-current', 'page')
    else expect(link).not.toHaveAttribute('aria-current')
  }
})

it('shows no Feed or Diaries to someone signed out', () => {
  mockAuth = { user: null, logout }
  render(<AppHeader />)
  expect(screen.queryByRole('link', { name: 'Feed' })).toBeNull()
  expect(screen.queryByRole('link', { name: 'Diaries' })).toBeNull()
})

it('the back link is on its own line, outside the bar', () => {
  render(<AppHeader back={{ href: '/diaries', label: '← Diaries' }} />)
  const back = screen.getByRole('link', { name: '← Diaries' })
  expect(back.closest('.app-header')).toBeNull()
  expect(back.closest('.app-header-backrow')).not.toBeNull()
})

it('tapping Feed while on the Feed loads it afresh, from the top', () => {
  ;(navigateTo as jest.Mock).mockClear()
  feed(3, '/feed')
  render(<AppHeader />)
  const notFollowed = !fireEvent.click(screen.getByRole('link', { name: 'Feed, 3 new' }))
  expect(notFollowed).toBe(true)
  expect(navigateTo).toHaveBeenCalledWith('/feed')
})

it('from another page, or into a new tab, Feed is an ordinary link', () => {
  ;(navigateTo as jest.Mock).mockClear()
  feed(3, '/diaries')
  const { rerender } = render(<AppHeader />)
  fireEvent.click(screen.getByRole('link', { name: 'Feed, 3 new' }))
  feed(3, '/feed')
  rerender(<AppHeader />)
  fireEvent.click(screen.getByRole('link', { name: 'Feed, 3 new' }), { ctrlKey: true })
  expect(navigateTo).not.toHaveBeenCalled()
})

it.each([
  [1, '1', '1 photo waiting'],
  [9, '9', '9 photos waiting'],
  [12, '9+', '12 photos waiting'],
])('%i waiting photos show as %s, on the picture and in the menu', (n, shown, label) => {
  mockFeed = { summary: { new_entries: 0, waiting_photos: n, home: '/diaries', own_diaries: [] }, pathname: '/diaries' }
  render(<AppHeader />)
  const button = screen.getByRole('button', { name: `Account menu, ${label}` })
  expect(button).toHaveTextContent(shown)
  fireEvent.click(button)
  expect(screen.getByRole('menuitem', { name: `Photo inbox, ${label}` })).toHaveTextContent(`Photo inbox ${shown}`)
})

it('shows no photo count when none wait, or the count is not known', () => {
  mockFeed = { summary: { new_entries: 0, waiting_photos: 0, home: '/diaries', own_diaries: [] }, pathname: '/diaries' }
  const { container, unmount } = render(<AppHeader />)
  expect(container.querySelector('.count-badge')).toBeNull()
  unmount()
  feed(null)
  expect(render(<AppHeader />).container.querySelector('.count-badge')).toBeNull()
})

it('the logo stands to the left of the name, and the link still reads "Perfect Day" (row 157)', () => {
  render(<AppHeader />)
  const brand = screen.getByRole('link', { name: 'Perfect Day' })
  expect(brand.firstElementChild?.tagName).toBe('svg')
  expect(brand.firstElementChild).toHaveAttribute('aria-hidden', 'true')
  expect(brand).toHaveTextContent(/^Perfect Day$/)
})

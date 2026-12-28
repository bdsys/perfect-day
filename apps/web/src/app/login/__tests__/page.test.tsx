import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import LoginPage from '../page'

let mockSearch = ''
const mockPush = jest.fn()
const mockReplace = jest.fn()
const mockNavigateTo = jest.fn()
const mockReplaceLocation = jest.fn()
let mockUser: { id: string } | null = null
const mockLogin = jest.fn()
jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush, replace: mockReplace }),
  useSearchParams: () => new URLSearchParams(mockSearch),
}))
jest.mock('@/lib/auth-context', () => ({
  useAuth: () => ({ user: mockUser, loading: false, login: mockLogin, loginWithGoogle: mockLoginWithGoogle }),
}))
const mockLoginWithGoogle = jest.fn()
jest.mock('@/lib/navigate', () => ({
  navigateTo: (u: string) => mockNavigateTo(u),
  replaceLocation: (u: string) => mockReplaceLocation(u),
}))
let mockCredential: ((t: string) => void) | undefined
jest.mock('@/components/GoogleSignInButton', () => ({
  __esModule: true,
  default: ({ onCredential }: { onCredential: (t: string) => void }) => {
    mockCredential = onCredential
    return null
  },
}))

const mockSignInNotice = jest.fn()
jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: { auth: { signInNotice: () => mockSignInNotice() } },
}))
beforeEach(() => mockSignInNotice.mockResolvedValue({ recently_restored: false }))

describe('LoginPage after a restore (Andrew, 2026-12-27)', () => {
  const HINT = "If your password doesn't work, choose Forgot password."

  it('says what to do when a changed password is the old one again', async () => {
    mockSignInNotice.mockResolvedValue({ recently_restored: true })
    render(<LoginPage />)
    expect(await screen.findByText(HINT)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Forgot password?' })).toHaveAttribute('href', '/forgot')
  })

  it.each([
    ['nothing was restored', () => Promise.resolve({ recently_restored: false })],
    ['the question fails', () => Promise.reject(new Error('offline'))],
  ])('says nothing when %s, and signing in works', async (_n, answer) => {
    mockSignInNotice.mockImplementation(answer)
    render(<LoginPage />)
    await waitFor(() => expect(mockSignInNotice).toHaveBeenCalled())
    expect(screen.queryByText(HINT)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Sign in' })).toBeEnabled()
  })
})

describe('LoginPage deletion notice', () => {
  it('shows the deletion notice', () => {
    mockSearch = 'deleted=2026-11-24T17:04:00Z'
    render(<LoginPage />)
    expect(
      screen.getByText('Your account will be deleted on Nov 24 at 9:04 AM. Log in before then to restore it.'),
    ).toBeInTheDocument()
  })

  it('mentions the emailed link only when one was sent (row 49)', () => {
    mockSearch = 'deleted=2026-11-24T17:04:00Z&emailed=1'
    render(<LoginPage />)
    expect(
      screen.getByText(
        "Your account will be deleted on Nov 24 at 9:04 AM. Log in before then to restore it, or use the link we're emailing you.",
      ),
    ).toBeInTheDocument()
  })

  it('ignores a value that is not a date', () => {
    mockSearch = 'deleted=banana'
    render(<LoginPage />)
    expect(screen.queryByText(/will be deleted/)).not.toBeInTheDocument()
  })

  it('shows no notice without the parameter', () => {
    mockSearch = ''
    render(<LoginPage />)
    expect(screen.queryByText(/will be deleted/)).not.toBeInTheDocument()
  })
})

it('links to the privacy policy (row 35)', () => {
  mockSearch = ''
  render(<LoginPage />)
  expect(screen.getByRole('link', { name: 'Privacy policy' })).toHaveAttribute('href', '/privacy')
  expect(screen.getByRole('link', { name: 'Terms of service' })).toHaveAttribute('href', '/terms')
})

describe('LoginPage return path', () => {
  beforeEach(() => {
    mockPush.mockClear()
    mockReplace.mockClear()
    mockNavigateTo.mockClear()
    mockReplaceLocation.mockClear()
    mockUser = null
  })

  async function signIn() {
    mockLogin.mockResolvedValue(undefined)
    render(<LoginPage />)
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@b.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'password1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
  }

  it('reaches a private share link by a full page load, not the router (row 81)', async () => {
    mockSearch = 'next=/s/abc'
    await signIn()
    await waitFor(() => expect(mockNavigateTo).toHaveBeenCalledWith('/s/abc'))
    expect(mockPush).not.toHaveBeenCalled()
  })

  it('keeps ordinary pages in the router', async () => {
    mockSearch = 'next=/diaries'
    await signIn()
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith('/diaries'))
    expect(mockNavigateTo).not.toHaveBeenCalled()
  })

  it('already signed in with a private link: replaces the page by a full load', () => {
    mockUser = { id: 'u1' }
    mockSearch = 'next=/s/abc'
    render(<LoginPage />)
    expect(mockReplaceLocation).toHaveBeenCalledWith('/s/abc')
    expect(mockReplace).not.toHaveBeenCalled()
  })

  it('already signed in with an ordinary page: uses router.replace', () => {
    mockUser = { id: 'u1' }
    mockSearch = 'next=/diaries'
    render(<LoginPage />)
    expect(mockReplace).toHaveBeenCalledWith('/diaries')
    expect(mockReplaceLocation).not.toHaveBeenCalled()
  })

  it('never leaves the site', async () => {
    mockSearch = 'next=/%09/evil.example'
    mockLogin.mockResolvedValue(undefined)
    render(<LoginPage />)
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@b.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'password1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith('/'))
  })

  it('goes to next after Google sign-in', async () => {
    mockSearch = 'next=/invite/tok'
    mockLoginWithGoogle.mockResolvedValue(undefined)
    render(<LoginPage />)
    mockCredential!('id-token')
    await waitFor(() => expect(mockNavigateTo).toHaveBeenCalledWith('/invite/tok'))
    expect(mockPush).not.toHaveBeenCalled()
  })

  it('goes to next after login', async () => {
    mockSearch = 'next=/invite/tok'
    mockLogin.mockResolvedValue(undefined)
    render(<LoginPage />)
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@b.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'password1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    await waitFor(() => expect(mockNavigateTo).toHaveBeenCalledWith('/invite/tok'))
    expect(mockPush).not.toHaveBeenCalled()
  })

  it('carries next to the register link', () => {
    mockSearch = 'next=/invite/tok'
    render(<LoginPage />)
    expect(screen.getByRole('link', { name: 'Register' })).toHaveAttribute('href', '/register?next=%2Finvite%2Ftok')
  })

  it('links to Forgot password', () => {
    render(<LoginPage />)
    expect(screen.getByRole('link', { name: 'Forgot password?' })).toHaveAttribute('href', '/forgot')
  })
})

it('has the logo at the top, leading to the public home page', () => {
  render(<LoginPage />)
  const logo = screen.getByRole('link', { name: 'Perfect Day' })
  expect(logo).toHaveAttribute('href', '/')
  expect(logo.querySelector('svg')).toBeInTheDocument()
  expect(logo.compareDocumentPosition(screen.getByRole('heading', { level: 1 }))).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
})

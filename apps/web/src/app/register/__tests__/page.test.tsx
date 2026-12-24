import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import RegisterPage from '../page'

const mockRegister = jest.fn()
const mockPush = jest.fn()
const mockReplace = jest.fn()
const mockNavigateTo = jest.fn()
const mockReplaceLocation = jest.fn()
let mockUser: { id: string } | null = null
let mockSearch = new URLSearchParams()

jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush, replace: mockReplace }),
  useSearchParams: () => mockSearch,
}))
jest.mock('@/lib/auth-context', () => ({
  useAuth: () => ({ user: mockUser, loading: false, register: mockRegister, loginWithGoogle: jest.fn() }),
}))
jest.mock('@/lib/navigate', () => ({
  navigateTo: (u: string) => mockNavigateTo(u),
  replaceLocation: (u: string) => mockReplaceLocation(u),
}))
jest.mock('@/components/GoogleSignInButton', () => ({
  __esModule: true,
  default: () => null,
}))

function fill() {
  fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@b.c' } })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'Password1!' } })
}

beforeEach(() => {
  mockRegister.mockReset().mockResolvedValue(undefined)
  mockPush.mockReset()
  mockReplace.mockReset()
  mockNavigateTo.mockReset()
  mockReplaceLocation.mockReset()
  mockUser = null
  mockSearch = new URLSearchParams()
})

describe('sign-up asks for the AI agreement (row 112)', () => {
  it('Create account stays off until the box is ticked', () => {
    render(<RegisterPage />)
    fill()
    const button = screen.getByRole('button', { name: 'Create account' })
    expect(button).toBeDisabled()
    fireEvent.click(screen.getByRole('checkbox'))
    expect(button).toBeEnabled()
  })

  it('signs up once the box is ticked', async () => {
    render(<RegisterPage />)
    fill()
    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }))
    await waitFor(() => expect(mockRegister).toHaveBeenCalledWith('a@b.c', 'Password1!', undefined, undefined))
    expect(mockPush).toHaveBeenCalledWith('/')
  })

  it('the box says what is sent and links to What we do with AI', () => {
    render(<RegisterPage />)
    const box = screen.getByRole('checkbox')
    expect(box).toBeRequired()
    const label = box.closest('label')!
    expect(label).toHaveTextContent('They are never sent my photos')
    const link = screen.getByRole('link', { name: 'What we do with AI' })
    expect(link).toHaveAttribute('href', '/ai')
    expect(label).toContainElement(link)
  })
})

// Andrew, 2026-12-23: one box for the terms, the privacy policy and the AI.
it('the one box covers the terms and the privacy policy, opened in new tabs so what was typed is kept (row 35)', () => {
  render(<RegisterPage />)
  expect(screen.getAllByRole('checkbox')).toHaveLength(1)
  const label = screen.getByRole('checkbox').closest('label')!
  expect(label).toHaveTextContent('I’m an adult, and I agree to the Terms of service and Privacy policy.')
  for (const [name, href] of [['Terms of service', '/terms'], ['Privacy policy', '/privacy'], ['What we do with AI', '/ai']]) {
    const link = screen.getByRole('link', { name })
    expect(label).toContainElement(link)
    expect(link).toHaveAttribute('href', href)
    expect(link).toHaveAttribute('target', '_blank')
  }
})

describe('signing up from an invite (row 127, R19)', () => {
  async function signUp() {
    render(<RegisterPage />)
    fill()
    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }))
    await waitFor(() => expect(mockRegister).toHaveBeenCalled())
  }

  it('sends the invite path, so the confirm email comes back to it', async () => {
    mockSearch = new URLSearchParams({ next: '/invite/Ab_c-9' })
    await signUp()
    expect(mockRegister).toHaveBeenCalledWith('a@b.c', 'Password1!', undefined, '/invite/Ab_c-9')
    expect(mockNavigateTo).toHaveBeenCalledWith('/invite/Ab_c-9')
    expect(mockPush).not.toHaveBeenCalled()
  })

  it.each(['/diaries', '/invite/abc?x=1', 'https://evil.example/invite/abc'])('sends no other next (%s)', async (next) => {
    mockSearch = new URLSearchParams({ next })
    await signUp()
    expect(mockRegister).toHaveBeenCalledWith('a@b.c', 'Password1!', undefined, undefined)
  })
})

describe('going on after sign-up (row 81)', () => {
  async function signUp() {
    render(<RegisterPage />)
    fill()
    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }))
    await waitFor(() => expect(mockRegister).toHaveBeenCalled())
  }

  it('reaches a private share link by a full page load, not the router', async () => {
    mockSearch = new URLSearchParams({ next: '/s/abc' })
    await signUp()
    await waitFor(() => expect(mockNavigateTo).toHaveBeenCalledWith('/s/abc'))
    expect(mockPush).not.toHaveBeenCalled()
  })

  it('keeps ordinary pages in the router', async () => {
    mockSearch = new URLSearchParams({ next: '/diaries' })
    await signUp()
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith('/diaries'))
    expect(mockNavigateTo).not.toHaveBeenCalled()
  })

  it('already signed in with a private link: replaces the page by a full load', () => {
    mockUser = { id: 'u1' }
    mockSearch = new URLSearchParams({ next: '/invite/tok' })
    render(<RegisterPage />)
    expect(mockReplaceLocation).toHaveBeenCalledWith('/invite/tok')
    expect(mockReplace).not.toHaveBeenCalled()
  })

  it('already signed in with an ordinary page: uses router.replace', () => {
    mockUser = { id: 'u1' }
    mockSearch = new URLSearchParams({ next: '/diaries' })
    render(<RegisterPage />)
    expect(mockReplace).toHaveBeenCalledWith('/diaries')
    expect(mockReplaceLocation).not.toHaveBeenCalled()
  })
})

it('has the logo at the top, leading to the public home page', () => {
  render(<RegisterPage />)
  const logo = screen.getByRole('link', { name: 'Perfect Day' })
  expect(logo).toHaveAttribute('href', '/')
  expect(logo.querySelector('svg')).toBeInTheDocument()
  expect(logo.compareDocumentPosition(screen.getByRole('heading', { level: 1 }))).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
})

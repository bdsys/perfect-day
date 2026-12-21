import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import RegisterPage from '../page'

const mockRegister = jest.fn()
const mockPush = jest.fn()
let mockSearch = new URLSearchParams()

jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush, replace: jest.fn() }),
  useSearchParams: () => mockSearch,
}))
jest.mock('@/lib/auth-context', () => ({
  useAuth: () => ({ user: null, loading: false, register: mockRegister, loginWithGoogle: jest.fn() }),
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
    expect(label).toHaveTextContent('We never send our AI partners your photos')
    const link = screen.getByRole('link', { name: 'What we do with AI' })
    expect(link).toHaveAttribute('href', '/ai')
    expect(label).toContainElement(link)
  })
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
    expect(mockPush).toHaveBeenCalledWith('/invite/Ab_c-9')
  })

  it.each(['/diaries', '/invite/abc?x=1', 'https://evil.example/invite/abc'])('sends no other next (%s)', async (next) => {
    mockSearch = new URLSearchParams({ next })
    await signUp()
    expect(mockRegister).toHaveBeenCalledWith('a@b.c', 'Password1!', undefined, undefined)
  })
})

import { render, screen, waitFor } from '@testing-library/react'
import NewRulePage from '../page'

// Row 108: signed out, the new-rule page sends the visitor to sign in instead of a blank page.

const mockReplace = jest.fn()
let mockAuth: { user: { id: string } | null; loading: boolean } = { user: null, loading: false }
jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace: mockReplace, push: jest.fn() }),
  useParams: () => ({ diaryId: 'd1' }),
}))
jest.mock('@/lib/auth-context', () => ({ useAuth: () => mockAuth }))
jest.mock('@/components/AppHeader', () => ({ __esModule: true, default: () => null }))
jest.mock('@/components/RuleForm', () => ({ RuleForm: () => <p>the rule form</p> }))

beforeEach(() => mockReplace.mockReset())

it('signed out: goes to sign-in and comes back to this page', async () => {
  mockAuth = { user: null, loading: false }
  render(<NewRulePage />)
  await waitFor(() => expect(mockReplace).toHaveBeenCalledWith('/login?next=%2Fdiaries%2Fd1%2Frules%2Fnew'))
  expect(screen.queryByText('the rule form')).toBeNull()
})

it('while sign-in is being checked: waits', () => {
  mockAuth = { user: null, loading: true }
  render(<NewRulePage />)
  expect(mockReplace).not.toHaveBeenCalled()
})

it('signed in: shows the form', () => {
  mockAuth = { user: { id: 'u1' }, loading: false }
  render(<NewRulePage />)
  expect(screen.getByText('the rule form')).toBeInTheDocument()
  expect(mockReplace).not.toHaveBeenCalled()
})

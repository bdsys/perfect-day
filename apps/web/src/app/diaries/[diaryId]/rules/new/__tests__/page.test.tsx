import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import NewRulePage from '../page'
import { api } from '@/lib/api'

// Row 108: signed out, the new-rule page sends the visitor to sign in instead of a blank page.

const mockReplace = jest.fn()
let mockAuth: { user: { id: string } | null; loading: boolean } = { user: null, loading: false }
jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace: mockReplace, push: jest.fn() }),
  useParams: () => ({ diaryId: 'd1' }),
}))
jest.mock('@/lib/auth-context', () => ({ useAuth: () => mockAuth }))
jest.mock('@/components/AppHeader', () => ({ __esModule: true, default: () => null }))
jest.mock('@/components/RuleForm', () => ({
  RuleForm: ({ onSave }: { onSave: (...rule: unknown[]) => void }) => (
    <button onClick={() => onSave('Swim', 'C', 'O', 'auto')}>the rule form</button>
  ),
}))
jest.mock('@/lib/api', () => ({ ...jest.requireActual('@/lib/api'), api: { rules: { create: jest.fn() } } }))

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

it('saves what happens to its entries (row 169)', async () => {
  mockAuth = { user: { id: 'u1' }, loading: false }
  ;(api.rules.create as jest.Mock).mockResolvedValue({})
  render(<NewRulePage />)
  fireEvent.click(screen.getByText('the rule form'))
  await waitFor(() => expect(api.rules.create).toHaveBeenCalledWith('d1', { name: 'Swim', condition: 'C', options: 'O', sharing: 'auto' }))
})

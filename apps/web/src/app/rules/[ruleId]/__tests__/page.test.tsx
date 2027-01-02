import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import EditRulePage from '../page'
import { api } from '@/lib/api'

jest.mock('next/navigation', () => ({ useRouter: () => ({ push: jest.fn(), replace: jest.fn() }), useParams: () => ({ ruleId: 'r1' }) }))
jest.mock('@/lib/auth-context', () => {
  const auth = { user: { id: 'u1' }, loading: false }
  return { useAuth: () => auth }
})
jest.mock('@/components/AppHeader', () => ({ __esModule: true, default: () => null }))
jest.mock('@/lib/api', () => ({ ...jest.requireActual('@/lib/api'), api: { rules: { get: jest.fn(), patch: jest.fn(), preview: jest.fn() } } }))
const patch = api.rules.patch as jest.Mock

beforeEach(async () => {
  patch.mockReset().mockResolvedValue({})
  ;(api.rules.preview as jest.Mock).mockResolvedValue({ matched_count: 0, examples: [] })
  ;(api.rules.get as jest.Mock).mockResolvedValue({
    id: 'r1', diary_id: 'd1', name: 'Zoo', enabled: true, sharing: 'auto', options: { recurring: 'per_instance', multi_day: 'per_day' },
    condition: { op: 'AND', children: [{ field: 'title', op: 'contains', value: 'zoo' }] },
  })
  render(<EditRulePage />)
  await act(async () => {})
})

it('a page that was open while sharing was turned off elsewhere does not turn it on again (row 169)', async () => {
  fireEvent.change(screen.getByLabelText('Rule name'), { target: { value: 'Zoo trips' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save Rule' }))
  await waitFor(() => expect(patch).toHaveBeenCalled())
  expect(patch.mock.calls[0][1]).toMatchObject({ name: 'Zoo trips' })
  expect(patch.mock.calls[0][1]).not.toHaveProperty('sharing')
})

it('saves what was chosen here', async () => {
  fireEvent.click(screen.getByRole('radio', { name: /^Keep as draft/ }))
  fireEvent.click(screen.getByRole('button', { name: 'Save Rule' }))
  await waitFor(() => expect(patch).toHaveBeenCalledWith('r1', expect.objectContaining({ sharing: 'draft' })))
})

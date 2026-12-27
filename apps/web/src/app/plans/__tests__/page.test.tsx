import { render, screen, waitFor } from '@testing-library/react'
import PlansPage from '../page'

const mockPlans = jest.fn()
jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: { plans: { list: () => mockPlans() } },
}))

let mockUser: { email: string; avatar: null } | null = null
jest.mock('@/lib/auth-context', () => ({ useAuth: () => ({ user: mockUser, avatarUrl: null, logout: jest.fn() }) }))
jest.mock('@/components/Bell', () => ({ Bell: () => null }))
jest.mock('@/components/Avatar', () => ({ __esModule: true, default: () => null }))

beforeEach(() => mockPlans.mockRejectedValue(new Error('down')))

const storageRow = () =>
  Array.from(screen.getByRole('rowheader', { name: 'Photo storage' }).closest('tr')!.querySelectorAll('td')).map(
    td => td.textContent,
  )

describe('PlansPage', () => {
  it('shows the photo storage the API gives, whatever it is', async () => {
    mockPlans.mockResolvedValue([
      { tier: 'free', plan_name: 'Free', storage_bytes: 3e9 },
      { tier: 'plus', plan_name: 'Plus', storage_bytes: 40e9 },
      { tier: 'family', plan_name: 'Family', storage_bytes: 500e9 },
    ])
    render(<PlansPage />)
    await waitFor(() => expect(storageRow()).toEqual(['3 GB', '40 GB', '500 GB']))
  })

  it('lists the plans, their limits and the coming-soon line', () => {
    render(<PlansPage />)
    expect(screen.getByRole('heading', { name: 'Plans' })).toBeInTheDocument()
    for (const name of ['Free', 'Plus', 'Family']) {
      expect(screen.getByRole('columnheader', { name })).toBeInTheDocument()
    }
    for (const row of ['Diaries', 'AI drafts per month', 'Photos per entry', 'Manual entries', 'Backfill', 'See when each person last looked']) {
      expect(screen.getByRole('rowheader', { name: row })).toBeInTheDocument()
    }
    const backfill = screen.getByRole('rowheader', { name: 'Backfill' }).closest('tr')!
    expect(Array.from(backfill.querySelectorAll('td')).map(td => td.textContent)).toEqual(['—', '✓', '✓'])
    const values = (name: string) =>
      Array.from(screen.getByRole('rowheader', { name }).closest('tr')!.querySelectorAll('td')).map(td => td.textContent)
    expect(values('People who can read')).toEqual(['3', '10 per diary', 'Unlimited'])
    expect(values('Editors')).toEqual(['—', '—', '✓'])
    expect(values('Photo storage')).toEqual(['…', '…', '…']) // the API is down: the rest stands
    expect(screen.getByText('Paid plans are coming soon.')).toBeInTheDocument()
  })

  it('offers the way back home only to someone signed in', () => {
    mockUser = null
    const { unmount } = render(<PlansPage />)
    expect(screen.queryByText('← Home')).toBeNull()
    unmount()
    mockUser = { email: 'a@example.com', avatar: null }
    render(<PlansPage />)
    expect(screen.getByText('← Home')).toHaveAttribute('href', '/')
  })
})

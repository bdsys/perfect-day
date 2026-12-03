import { render, screen, fireEvent, act } from '@testing-library/react'
import RulesListPage from '../page'
import { api, ApiError, type Rule } from '@/lib/api'
import { BACKFILL_LIMIT_NOTE, readOnlyBanner } from '@/lib/plan'

jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return { ...actual, api: { diaries: { get: jest.fn() }, rules: { list: jest.fn(), patch: jest.fn(), delete: jest.fn(), apply: jest.fn() } } }
})
jest.mock('@/lib/auth-context', () => {
  const value = { user: { id: 'u1', email: 'a@b.com' }, loading: false }
  return { useAuth: () => value }
})
jest.mock('next/navigation', () => {
  const router = { push: jest.fn(), replace: jest.fn() }
  const params = { diaryId: 'd1' }
  return { useRouter: () => router, useParams: () => params }
})

const rule = { id: 'r1', diary_id: 'd1', name: 'Soccer', enabled: true, last_applied_at: null } as Rule
const refused = (source: string) => new ApiError(403, 'tier_limit', 'tier_limit', { source })

beforeEach(() => {
  jest.clearAllMocks()
  ;(api.rules.list as jest.Mock).mockResolvedValue([rule])
  ;(api.diaries.get as jest.Mock).mockResolvedValue({ id: 'd1', subject_name: 'Emma' })
})

const withSource = (source: string) => ({ ...rule, name: `R-${source}`, source })

describe('where a rule came from', () => {
  it('labels auto and AI rules, and nothing for the owner\'s own', async () => {
    ;(api.rules.list as jest.Mock).mockResolvedValue(
      ['user', 'auto_name', 'auto_learned', 'ai'].map(withSource).map((r, i) => ({ ...r, id: `r${i}` })),
    )
    render(<RulesListPage />)
    await screen.findByText('R-user')
    expect(screen.getAllByText('Auto-created')).toHaveLength(2)
    expect(screen.getAllByText('AI-suggested')).toHaveLength(1)
  })
})

describe('the link to settings', () => {
  const SENTENCE = /by themselves\./
  const link = () => screen.queryByRole('link', { name: 'settings' })

  it('shows when the diary has no name and there are no rules', async () => {
    ;(api.rules.list as jest.Mock).mockResolvedValue([])
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ id: 'd1', subject_name: '  ' })
    render(<RulesListPage />)
    expect(await screen.findByText(SENTENCE)).toBeInTheDocument()
    expect(screen.getByText(/Add a name in/)).toBeInTheDocument()
    expect(link()).toHaveAttribute('href', '/diaries/d1/settings')
  })

  it('shows above rules made by "Always add ...?", which don\'t stop the name rule', async () => {
    ;(api.rules.list as jest.Mock).mockResolvedValue([withSource('auto_learned')])
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ id: 'd1', subject_name: null })
    render(<RulesListPage />)
    expect(await screen.findByText(SENTENCE)).toBeInTheDocument()
    expect(link()).toHaveAttribute('href', '/diaries/d1/settings')
    expect(screen.getByText('Auto-created')).toBeInTheDocument()
  })

  it.each(['user', 'ai', 'auto_name'] as const)('does not show next to a rule that is %s', async (source) => {
    ;(api.rules.list as jest.Mock).mockResolvedValue(
      ['auto_learned' as const, source].map(withSource).map((r, i) => ({ ...r, id: `r${i}` })),
    )
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ id: 'd1', subject_name: null })
    render(<RulesListPage />)
    await screen.findByText('Auto-Creation Rules')
    await act(async () => {})
    expect(screen.queryByText(SENTENCE)).not.toBeInTheDocument()
  })

  it('shows for a null name too', async () => {
    ;(api.rules.list as jest.Mock).mockResolvedValue([])
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ id: 'd1', subject_name: null })
    render(<RulesListPage />)
    expect(await screen.findByText(SENTENCE)).toBeInTheDocument()
  })

  it('is left out when the diary has a name', async () => {
    ;(api.rules.list as jest.Mock).mockResolvedValue([])
    render(<RulesListPage />)
    await screen.findByText(/No rules yet/)
    expect(link()).toBeNull()
  })

  it('is left out when there are rules', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ id: 'd1', subject_name: null })
    render(<RulesListPage />)
    await screen.findByText('Soccer')
    expect(link()).toBeNull()
  })

  it('is left out, and the page works, when loading the diary fails', async () => {
    ;(api.rules.list as jest.Mock).mockResolvedValue([])
    ;(api.diaries.get as jest.Mock).mockRejectedValue(new Error('boom'))
    render(<RulesListPage />)
    await screen.findByText(/No rules yet/)
    expect(link()).toBeNull()
    expect(screen.getByRole('button', { name: '+ New Rule' })).toBeInTheDocument()
  })
})

it('a refused toggle shows the read-only copy, never the raw code', async () => {
  ;(api.rules.patch as jest.Mock).mockRejectedValue(refused('diary_read_only'))
  render(<RulesListPage />)
  fireEvent.click(await screen.findByRole('button', { name: 'Disable' }))
  expect(await screen.findByText(readOnlyBanner(null))).toBeInTheDocument()
  expect(screen.queryByText(/tier_limit/)).toBeNull()
})

it('a refused Apply (backfill) shows the backfill note, never the raw code', async () => {
  ;(api.rules.apply as jest.Mock).mockRejectedValue(refused('backfill'))
  render(<RulesListPage />)
  fireEvent.click(await screen.findByRole('button', { name: 'Apply' }))
  expect(await screen.findByText(BACKFILL_LIMIT_NOTE)).toBeInTheDocument()
  expect(screen.queryByText(/tier_limit/)).toBeNull()
})

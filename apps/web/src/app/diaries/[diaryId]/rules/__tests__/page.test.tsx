import { render, screen, fireEvent, act } from '@testing-library/react'
import RulesListPage from '../page'
import { api, ApiError, type Rule } from '@/lib/api'
import { BACKFILL_LIMIT_NOTE, readOnlyBanner } from '@/lib/plan'

jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return { ...actual, api: { diaries: { get: jest.fn() }, rules: { list: jest.fn(), patch: jest.fn(), delete: jest.fn(), apply: jest.fn(), suggestionsReady: jest.fn(), suggest: jest.fn(), create: jest.fn() } } }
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
  ;(api.rules.suggestionsReady as jest.Mock).mockResolvedValue({ ready: true })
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

describe('Apply on a rule that is off', () => {
  const HINT = 'Turn this rule on to use it on past days.'

  it('is gray with the reason', async () => {
    ;(api.rules.list as jest.Mock).mockResolvedValue([{ ...rule, enabled: false }])
    render(<RulesListPage />)
    const apply = await screen.findByRole('button', { name: 'Apply' })
    const picker = screen.getByRole('combobox')
    const hint = screen.getByText(HINT)
    expect(apply).toBeDisabled()
    expect(picker).toBeDisabled()
    expect(hint.id).toBeTruthy()
    expect(apply.getAttribute('aria-describedby')).toBe(hint.id)
    expect(picker.getAttribute('aria-describedby')).toBe(hint.id)
  })

  it('turning it on makes Apply work again', async () => {
    ;(api.rules.list as jest.Mock).mockResolvedValue([{ ...rule, enabled: false }])
    ;(api.rules.patch as jest.Mock).mockResolvedValue({ ...rule, enabled: true })
    render(<RulesListPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Enable' }))
    await screen.findByRole('button', { name: 'Disable' })
    expect(screen.getByRole('button', { name: 'Apply' })).toBeEnabled()
    expect(screen.getByRole('combobox')).toBeEnabled()
    expect(screen.queryByText(HINT)).toBeNull()
  })

  it('a refused Apply because the rule is off shows the hint, never the code', async () => {
    ;(api.rules.apply as jest.Mock).mockRejectedValue(new ApiError(409, 'rule_disabled', 'rule_disabled'))
    render(<RulesListPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Apply' }))
    expect(await screen.findByText(HINT)).toBeInTheDocument()
    expect(screen.getByText('Disabled')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled()
    expect(screen.queryByText(/rule_disabled/)).toBeNull()
  })
})

describe('rules from the AI', () => {
  const button = { name: 'Generate rules with AI' }
  const suggestion = { name: 'Events called Swim', condition: { op: 'AND', children: [] }, matched_count: 2, examples: [] }

  it('an added rule joins the list, marked AI-suggested', async () => {
    ;(api.rules.suggest as jest.Mock).mockResolvedValue({ suggestions: [suggestion] })
    ;(api.rules.create as jest.Mock).mockResolvedValue({ ...rule, id: 'r9', name: 'Events called Swim', source: 'ai' })
    render(<RulesListPage />)
    fireEvent.click(await screen.findByRole('button', button))
    fireEvent.click(await screen.findByRole('button', { name: 'Add Events called Swim' }))
    expect(await screen.findByText('AI-suggested')).toBeInTheDocument()
    expect(api.rules.create).toHaveBeenCalledWith('d1', { name: 'Events called Swim', condition: suggestion.condition, source: 'ai' })
  })

  it('a rule the server already had is not listed twice', async () => {
    ;(api.rules.list as jest.Mock).mockResolvedValue([{ ...rule, source: 'ai' }])
    ;(api.rules.suggest as jest.Mock).mockResolvedValue({ suggestions: [suggestion] })
    ;(api.rules.create as jest.Mock).mockResolvedValue({ ...rule, source: 'ai' })
    render(<RulesListPage />)
    fireEvent.click(await screen.findByRole('button', button))
    fireEvent.click(await screen.findByRole('button', { name: 'Add Events called Swim' }))
    await screen.findByText('Added')
    expect(screen.getAllByText('AI-suggested')).toHaveLength(1)
  })

  it('is gray in a read-only diary', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ id: 'd1', subject_name: 'Emma', plan: { read_only: true, plan_name: 'Free', ai_drafts_limit: 5 } })
    render(<RulesListPage />)
    expect(await screen.findByRole('button', button)).toBeDisabled()
    expect(screen.getByText(readOnlyBanner('Free'))).toBeInTheDocument()
  })

  it('shows the plan\'s AI drafts line', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ id: 'd1', subject_name: 'Emma', plan: { read_only: false, plan_name: 'Free', ai_drafts_limit: 5 } })
    ;(api.rules.suggest as jest.Mock).mockResolvedValue({ suggestions: [suggestion] })
    render(<RulesListPage />)
    fireEvent.click(await screen.findByRole('button', button))
    expect(await screen.findByText('Each new entry uses 1 of your 5 AI drafts a month.')).toBeInTheDocument()
  })

  it('the rest of the page works without it', async () => {
    ;(api.rules.suggestionsReady as jest.Mock).mockRejectedValue(new Error('down'))
    render(<RulesListPage />)
    expect(await screen.findByText('Soccer')).toBeInTheDocument()
    expect(screen.queryByRole('button', button)).toBeNull()
  })

  it('is not there for people who are not the owner', async () => {
    ;(api.rules.list as jest.Mock).mockRejectedValue(new ApiError(403, 'forbidden'))
    render(<RulesListPage />)
    await screen.findByText('Only the diary owner can set up auto-creation rules.')
    expect(screen.queryByRole('button', button)).toBeNull()
    expect(api.rules.suggestionsReady).not.toHaveBeenCalled()
  })
})

it('says which rules share automatically or keep drafts (row 169)', async () => {
  ;(api.rules.list as jest.Mock).mockResolvedValue(
    (['ask', 'draft', 'auto'] as const).map((sharing) => ({ ...rule, id: sharing, name: `R-${sharing}`, sharing })),
  )
  render(<RulesListPage />)
  await screen.findByText('R-ask')
  expect(screen.getAllByText('Shares automatically')).toHaveLength(1)
  expect(screen.getAllByText('Keeps drafts')).toHaveLength(1)
})

import { render, screen, waitFor, fireEvent, within } from '@testing-library/react'
import DiariesPage from '../page'
import { api, type MyPlan } from '@/lib/api'

jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return {
    ...actual,
    api: {
      diaries: {
        list: jest.fn().mockResolvedValue([]),
        create: jest.fn(),
      },
      auth: { myPlan: jest.fn() },
      selfShares: { list: jest.fn().mockResolvedValue({ entries: [] }) },
    },
  }
})

let mockAuthUser: Record<string, unknown> = { id: 'u1', email: 'a@b.com' }
jest.mock('@/lib/auth-context', () => ({
  useAuth: () => ({
    user: mockAuthUser,
    loading: false,
    logout: jest.fn(),
  }),
}))

jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn() }),
  useSearchParams: () => new URLSearchParams(),
}))

const plusPlan = {
  tier: 'plus', plan_name: 'Plus', diaries_limit: 2, diaries_used: 0, ai_drafts_limit: null, ai_drafts_used: 0,
  ai_drafts_left: null, resets_on: '2026-12-01', photos_per_entry: null, read_only_diary_ids: [],
  backfill: true, scan_past_days_max: null, people_per_diary: 3, editors: false, last_looked: false,
  storage: { used_bytes: 0, limit_bytes: 1, photos: 0, near_full: false, full: false },
} as MyPlan

// GoogleStatusBanner uses Suspense + useSearchParams; supress console errors
beforeEach(() => {
  ;(api.auth.myPlan as jest.Mock).mockResolvedValue(plusPlan)
  jest.spyOn(console, 'error').mockImplementation(() => {})
})
beforeEach(() => { (api.diaries.list as jest.Mock).mockResolvedValue([]) })
beforeEach(() => {
  mockAuthUser = { id: 'u1', email: 'a@b.com' }
  sessionStorage.clear()
})
afterEach(() => {
  (console.error as jest.Mock).mockRestore()
})

describe('DiariesPage', () => {
  it('renders a "New diary" link pointing to /diaries/new', async () => {
    render(<DiariesPage />)
    await waitFor(() => {
      const link = screen.getByRole('link', { name: /new diary/i })
      expect(link).toHaveAttribute('href', '/diaries/new')
    })
  })

  it('does not render an inline create form', async () => {
    render(<DiariesPage />)
    await waitFor(() => {
      expect(screen.queryByRole('heading', { name: /create a diary/i })).not.toBeInTheDocument()
    })
  })
})

describe('DiariesPage plan', () => {
  it('Free at the limit: red badge, disabled New diary with the diary note', async () => {
    ;(api.auth.myPlan as jest.Mock).mockResolvedValue({
      ...plusPlan, tier: 'free', plan_name: 'Free', diaries_limit: 1, diaries_used: 1,
      ai_drafts_limit: 5, ai_drafts_left: 5, photos_per_entry: 1,
    })
    render(<DiariesPage />)
    const badge = await screen.findByRole('button', { name: 'Diaries: 0 of 1 left' })
    expect(badge).toHaveAttribute('data-color', 'red')
    const btn = screen.getByRole('button', { name: 'New diary' })
    expect(btn).toBeDisabled()
    expect(document.getElementById(btn.getAttribute('aria-describedby')!)).toHaveTextContent('Free plan: 1 diary.')
    expect(screen.queryByRole('link', { name: /new diary/i })).not.toBeInTheDocument()
  })

  it('tapping the Free badge shows every limit', async () => {
    ;(api.auth.myPlan as jest.Mock).mockResolvedValue({
      ...plusPlan, tier: 'free', plan_name: 'Free', diaries_limit: 1, diaries_used: 0,
      ai_drafts_limit: 5, ai_drafts_used: 2, ai_drafts_left: 3, photos_per_entry: 1,
    })
    render(<DiariesPage />)
    const badge = await screen.findByRole('button', { name: 'Diaries: 1 of 1 left' })
    expect(badge).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(badge)
    const items = screen.getAllByRole('listitem').map((li) => li.textContent)
    expect(items).toEqual([
      'Diaries 1 of 1 left',
      'AI drafts 3 of 5 left · resets Dec 1',
      'Photos per entry 1',
      'People per diary 3',
    ])
  })

  it('Plus below the limit shows no badge and a New diary link', async () => {
    render(<DiariesPage />)
    expect(await screen.findByRole('link', { name: /new diary/i })).toBeInTheDocument()
    expect(screen.queryByText(/Diaries:/)).not.toBeInTheDocument()
  })

  it('Plus at the limit has no badge but the button is disabled with the note', async () => {
    ;(api.auth.myPlan as jest.Mock).mockResolvedValue({ ...plusPlan, diaries_used: 2 })
    render(<DiariesPage />)
    expect(await screen.findByRole('button', { name: 'New diary' })).toBeDisabled()
    expect(screen.getByText('Plus plan: 2 diaries.')).toBeInTheDocument()
    expect(screen.queryByText(/Diaries:/)).not.toBeInTheDocument()
  })
})

const base = {
  slug: 's', subject_name: null, subject_relation: 'child', voice_override: null, tone_hint: '', scan_enabled: true,
  lat: null, lon: null, location_name: null, deleted_at: null, hard_delete_after: null, created_at: '2026-01-01',
  timezone: 'America/Los_Angeles', scan_interval_minutes: 60,
}

describe('DiariesPage sharing', () => {
  it('shows no creation prompts while the list is still loading', async () => {
    ;(api.diaries.list as jest.Mock).mockReturnValue(new Promise(() => {}))
    ;(api.auth.myPlan as jest.Mock).mockResolvedValue({ ...plusPlan, tier: 'free', plan_name: 'Free', diaries_limit: 1, diaries_used: 0 })
    render(<DiariesPage />)
    await waitFor(() => expect(api.auth.myPlan).toHaveBeenCalled())
    await new Promise((r) => setTimeout(r, 0))
    expect(screen.queryByText('New diary')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Diaries:/ })).not.toBeInTheDocument()
  })

  it('shows the owner on a shared card, the counter on an owned one, and the read-only line', async () => {
    ;(api.diaries.list as jest.Mock).mockResolvedValue([
      { ...base, id: 'a', name: 'Mine', role: 'owner', owner_name: 'Me', people: { used: 2, limit: 3 } },
      { ...base, id: 'b', name: 'Old', role: 'owner', owner_name: 'Me', people: { used: 0, limit: 3 } },
      { ...base, id: 'c', name: 'Moms', role: 'viewer', owner_name: 'Mom', people: null },
    ])
    ;(api.auth.myPlan as jest.Mock).mockResolvedValue({ ...plusPlan, read_only_diary_ids: ['b'] })
    render(<DiariesPage />)
    expect(await screen.findByText('Shared by Mom')).toBeInTheDocument()
    expect(screen.getByText('You own this · Shared with 2 of 3 people')).toBeInTheDocument()
    expect(screen.getByText('You own this')).toBeInTheDocument()
    expect(await screen.findByText('Read-only on the Plus plan')).toBeInTheDocument()
    // Time zone and scan times are in the diary's settings, not here.
    expect(screen.queryByText(/Scan every|Los_Angeles/)).not.toBeInTheDocument()
  })

  it('a person with only shared diaries sees no badge, no New diary, and a way to create one', async () => {
    ;(api.diaries.list as jest.Mock).mockResolvedValue([
      { ...base, id: 'c', name: 'Moms', role: 'viewer', owner_name: 'Mom', people: null },
    ])
    ;(api.auth.myPlan as jest.Mock).mockResolvedValue({ ...plusPlan, tier: 'free', plan_name: 'Free', diaries_limit: 1, diaries_used: 1 })
    render(<DiariesPage />)
    expect(await screen.findByText('Shared by Mom')).toBeInTheDocument()
    expect(screen.queryByText(/New diary/)).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Photos' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Deleted diaries' })).not.toBeInTheDocument()
    expect(screen.queryByText(/Diaries:/)).not.toBeInTheDocument()
    expect(screen.queryByText(/Diaries: |Free plan: 1 diary/)).not.toBeInTheDocument()
    expect(screen.queryByText(/Create your first one/)).not.toBeInTheDocument()
    expect(screen.getByText(/Want a diary of your own\?/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Create one' })).toHaveAttribute('href', '/diaries/new')
  })
})

describe('DiariesPage: guest photos banner', () => {
  const d = (over: object) => ({
    id: 'd1', name: 'Emma diary', role: 'owner', timezone: 'UTC', scan_interval_minutes: 60, owner_name: 'Me', ...over,
  })

  it('waiting_banner_on_diary_page_and_list', async () => {
    ;(api.diaries.list as jest.Mock).mockResolvedValue([
      d({ guest_photos: { waiting: 2, first_delete_after: '2027-01-03' } }),
      d({ id: 'd2', name: 'Sam diary', guest_photos: null }),
    ])
    render(<DiariesPage />)
    const status = await screen.findByRole('status')
    expect(status).toHaveTextContent('2 photos from guests are waiting. The first is deleted Sun 3 Jan.')
    expect(screen.getAllByRole('status')).toHaveLength(1)
    expect(within(status).getByRole('link', { name: 'Review' })).toHaveAttribute('href', '/photo-inbox?diary=d1')
  })
})

describe('DiariesPage: yours and shared, kept apart (row 121)', () => {
  const mine = { ...base, id: 'a', name: 'Mine', role: 'owner', owner_name: 'Me', people: { used: 0, limit: 3 } }
  const shared = (id: string, over: object) => ({
    ...base, id, name: `Shared ${id}`, role: 'viewer', owner_name: 'Sam', people: null,
    owner: { id: 'p1', name: 'Sam', avatar: { kind: 'initial' } }, new_entries: 0, ...over,
  })
  const show = (...diaries: object[]) => {
    ;(api.diaries.list as jest.Mock).mockResolvedValue(diaries)
    render(<DiariesPage />)
  }
  const section = (name: string) => screen.findByRole('region', { name })

  it('puts each diary under its own heading', async () => {
    show(shared('b', {}), mine)
    const yours = await section('Your diaries')
    const theirs = await section('Shared with you')
    expect(within(yours).getByRole('link', { name: /Mine/ })).toHaveAttribute('href', '/diaries/a')
    expect(within(yours).queryByText('Shared b')).toBeNull()
    expect(within(theirs).getByRole('link', { name: /Shared b/ })).toHaveAttribute('href', '/diaries/b')
    expect(within(theirs).queryByText('Mine')).toBeNull()
    for (const name of ['New diary', 'Photos', 'Deleted diaries']) {
      expect(within(yours).getByRole('link', { name })).toBeInTheDocument()
    }
  })

  it('says what you can do in a shared diary, and what is new there', async () => {
    show(
      shared('b', { new_entries: 2 }),
      shared('c', { role: 'editor', new_entries: 1 }),
      shared('d', { new_entries: 0, new_photos: 4 }),
    )
    const cards = within(await section('Shared with you')).getAllByRole('link', { name: /^Shared|Shared by/ })
    expect(within(cards[0]).getByText('Can view')).toBeInTheDocument()
    expect(within(cards[0]).getByText('2 new entries')).toBeInTheDocument()
    expect(within(cards[0]).getByText('Shared by Sam')).toBeInTheDocument()
    expect(within(cards[1]).getByText('Can edit')).toBeInTheDocument()
    expect(within(cards[1]).getByText('1 new entry')).toBeInTheDocument()
    expect(within(cards[1]).queryByText(/new photo/)).toBeNull()
    expect(within(cards[2]).queryByText(/new entr/)).toBeNull()
    expect(within(cards[2]).getByText('4 new photos')).toBeInTheDocument()
  })

  it('shows only the section that has something in it', async () => {
    show(mine)
    await section('Your diaries')
    expect(screen.queryByRole('heading', { name: 'Shared with you' })).toBeNull()
  })

  it('someone who owns none sees no "Your diaries"', async () => {
    show(shared('b', {}))
    await section('Shared with you')
    expect(screen.queryByRole('heading', { name: 'Your diaries' })).toBeNull()
  })
})

describe('what others said on your diaries (row 122)', () => {
  const own = (over: object) => ({ id: 'd1', name: 'Leo’s Diary', role: 'owner', owner_name: 'Me', ...over })

  it.each([
    [{ new_comments: 2, new_reactions: 1 }, ['2 new comments', '1 new reaction']],
    [{ new_comments: 1, new_reactions: 3 }, ['1 new comment', '3 new reactions']],
    [{ new_comments: 0, new_reactions: 0 }, []],
    [{}, []],
  ])('%j', async (over, tags) => {
    ;(api.diaries.list as jest.Mock).mockResolvedValue([own(over)])
    render(<DiariesPage />)
    const card = await screen.findByRole('link', { name: /Leo’s Diary/ })
    expect(within(card).queryAllByText(/comment|reaction/).map((t) => t.textContent)).toEqual(tags)
  })
})

describe('DiariesPage: confirm your email (row 127, R23)', () => {
  it('asks only when a confirm link was actually sent', async () => {
    mockAuthUser = { id: 'u1', email: 'andrew@example.com', email_verified: false, confirm_pending: true }
    render(<DiariesPage />)
    expect(await screen.findByText(/Confirm your email: we sent a link to a•••@example\.com\./)).toBeInTheDocument()
  })

  it('says nothing to an account from before row 127 that was never sent one', async () => {
    mockAuthUser = { id: 'u1', email: 'andrew@example.com', email_verified: false, confirm_pending: false }
    render(<DiariesPage />)
    await screen.findByRole('link', { name: /new diary/i })
    expect(screen.queryByText(/Confirm your email/)).not.toBeInTheDocument()
  })
})

it('has the banner of an entry that is about to be shared (row 169)', async () => {
  ;(api.selfShares.list as jest.Mock).mockResolvedValueOnce({
    entries: [{ entry_id: 'e7', title: 'Zoo', diary_id: 'd1', diary_name: 'Nora', shares_at: null, people: 2 }],
  })
  render(<DiariesPage />)
  expect(await screen.findByRole('region', { name: 'About to be shared' })).toHaveTextContent("'Zoo' in Nora will be shared")
})

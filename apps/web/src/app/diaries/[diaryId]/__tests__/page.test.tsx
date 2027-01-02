import { render, screen, fireEvent, waitFor, act, within } from '@testing-library/react'
import DiaryDetailPage from '../page'
import { api, ApiError, type BackfillRun, type ScanRun } from '@/lib/api'
import { navigateTo } from '@/lib/navigate'

jest.mock('@/lib/navigate', () => ({ navigateTo: jest.fn() }))

jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return {
    ...actual,
    api: {
      diaries: {
        get: jest.fn(),
        entriesSeen: jest.fn().mockResolvedValue(undefined),
        getScanConfig: jest.fn(),
        triggerBackfill: jest.fn(),
        getBackfillRun: jest.fn(),
        cancelBackfillRun: jest.fn(),
        listScanRuns: jest.fn(),
        triggerScan: jest.fn(),
      },
      entries: { publish: jest.fn(), keepAsDraft: jest.fn(), list: jest.fn(), get: jest.fn(), aiStatus: jest.fn(), draftSummary: jest.fn(), markDraftsSeen: jest.fn(), search: jest.fn() },
      selfShares: { list: jest.fn().mockResolvedValue({ entries: [] }) },
      sharing: { remove: jest.fn(), decline: jest.fn() },
      integrations: { list: jest.fn(), getGoogleAuthUrl: jest.fn() },
      wishLists: { comingUp: jest.fn() },
      onThisDay: { diary: jest.fn() },
      specialDays: { suggested: jest.fn() },
      talk: { newIn: jest.fn(), allSeen: jest.fn() },
    },
  }
})

const mockRefreshCount = jest.fn()
jest.mock('@/lib/feed-summary', () => ({
  useFeedSummary: () => ({ summary: null, failed: false, pathname: null, refresh: mockRefreshCount }),
}))

// One stable value, like the real provider: a new object per render would re-run the page's load effect.
jest.mock('@/lib/auth-context', () => {
  const value = { user: { id: 'u1', email: 'a@b.com' }, loading: false }
  return { useAuth: () => value }
})

const mockPush = jest.fn()
jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush, replace: jest.fn() }),
  useParams: () => ({ diaryId: 'diary-1' }),
}))

const NOTE = "2 events couldn't be saved or checked. Run the backfill again to retry them."

function completedRun(error: string | null): BackfillRun {
  return {
    id: 'run-1',
    diary_id: 'diary-1',
    from_date: '2026-05-01',
    to_date: '2026-05-14',
    sources: ['google_calendar'],
    status: 'completed',
    started_at: '2026-11-14T10:00:00Z',
    completed_at: '2026-11-14T10:01:00Z',
    events_ingested: 5,
    entries_created: 2,
    error,
  }
}

async function runBackfill(run: BackfillRun) {
  ;(api.diaries.triggerBackfill as jest.Mock).mockResolvedValue(run)
  ;(api.diaries.getBackfillRun as jest.Mock).mockResolvedValue(run)
  render(<DiaryDetailPage />)
  const open = await screen.findByRole('button', { name: 'Backfill' })
  await waitFor(() => expect(open).not.toBeDisabled())
  fireEvent.click(open)
  fireEvent.change(screen.getByLabelText('From date'), { target: { value: '2026-05-01' } })
  fireEvent.change(screen.getByLabelText('To date'), { target: { value: '2026-05-14' } })
  fireEvent.click(screen.getByRole('button', { name: 'Start backfill' }))
  await screen.findByText('Backfill complete')
}

beforeEach(() => {
  jest.clearAllMocks()
  ;(api.diaries.get as jest.Mock).mockResolvedValue({ id: 'diary-1', name: 'Emma diary', role: 'owner', owner_name: 'Me' })
  ;(api.diaries.getScanConfig as jest.Mock).mockResolvedValue({
    can_scan: true,
    calendar: 'connected',
    scan_enabled: true,
    scan_interval_minutes: 60,
    last_scan_status: null,
    next_scan_after: null,
    consecutive_failures: 0,
  })
  ;(api.diaries.listScanRuns as jest.Mock).mockResolvedValue([])
  ;(api.entries.list as jest.Mock).mockResolvedValue([])
  ;(api.entries.draftSummary as jest.Mock).mockResolvedValue({ newDrafts: 0, writing: 0 })
  ;(api.entries.markDraftsSeen as jest.Mock).mockResolvedValue(undefined)
  ;(api.integrations.list as jest.Mock).mockResolvedValue([])
  ;(api.wishLists.comingUp as jest.Mock).mockResolvedValue({ wish_lists: [] })
  ;(api.onThisDay.diary as jest.Mock).mockResolvedValue({ kind: 'years', memories: [] })
  ;(api.talk.newIn as jest.Mock).mockResolvedValue({ as_of: '2026-12-29T10:00:00Z', entries: [] })
  ;(api.specialDays.suggested as jest.Mock).mockResolvedValue({ days: [] })
})

describe('DiaryDetailPage photo counts (row 146)', () => {
  it.each([[5, '• 5 photos'], [1, '• 1 photo'], [0, null]])('an entry with %i photos', async (n, says) => {
    ;(api.entries.list as jest.Mock).mockResolvedValue([{
      id: 'e1', entry_date: '2026-05-16', entry_end_date: null, title: 'At the beach', status: 'published',
      body_markdown: 'Sand.', events: [], photos: Array.from({ length: n }, (_, i) => ({ id: `p${i}` })),
    }])
    render(<DiaryDetailPage />)
    const card = await screen.findByRole('link', { name: /At the beach/ })
    if (says) expect(within(card).getByText(says)).toBeInTheDocument()
    else expect(within(card).queryByText(/photo/)).toBeNull()
  })

  it.each([[2, '• 2 tagged'], [1, '• 1 tagged'], [0, null]])('an entry with %i people tagged', async (n, says) => {
    ;(api.entries.list as jest.Mock).mockResolvedValue([{
      id: 'e1', entry_date: '2026-05-16', entry_end_date: null, title: 'At the beach', status: 'published',
      body_markdown: 'Sand.', events: [], photos: [], tags: Array.from({ length: n }, (_, i) => ({ id: `t${i}`, name: `Friend ${i}`, avatar: { kind: 'initial' } })),
    }])
    render(<DiaryDetailPage />)
    const card = await screen.findByRole('link', { name: /At the beach/ })
    if (says) expect(within(card).getByText(says)).toBeInTheDocument()
    else expect(within(card).queryByText(/tagged/)).toBeNull()
  })
})

describe('DiaryDetailPage special days (row 140)', () => {
  const suggested = api.specialDays.suggested as jest.Mock
  const card = () => screen.queryByRole('region', { name: 'Special days' })
  const asRole = (role: string, plan: unknown = null) =>
    (api.diaries.get as jest.Mock).mockResolvedValue({ id: 'diary-1', name: 'Emma diary', role, owner_name: 'Sam', plan })

  it.each(['owner', 'editor'])('offers the %s an entry', async (role) => {
    asRole(role)
    suggested.mockResolvedValue({ days: [{ day: 'christmas_eve', name: 'Christmas Eve', date: '2027-12-24', childs: false, monthly: false }] })
    render(<DiaryDetailPage />)
    await waitFor(() => expect(card()).toBeInTheDocument())
    expect(suggested.mock.calls).toEqual([['diary-1']])
  })

  it('asks nothing for a viewer, or on a read-only diary', async () => {
    asRole('viewer')
    const { unmount } = render(<DiaryDetailPage />)
    await screen.findByText('Shared by Sam')
    await act(async () => {})
    unmount()
    asRole('owner', { plan_name: 'Free', read_only: true })
    render(<DiaryDetailPage />)
    await screen.findByRole('link', { name: 'Upgrade now' })
    await act(async () => {})
    expect(suggested).not.toHaveBeenCalled()
  })

  it('a fault there leaves the page as it was', async () => {
    suggested.mockRejectedValue(new Error('down'))
    render(<DiaryDetailPage />)
    expect(await screen.findByRole('heading', { name: 'Emma diary' })).toBeInTheDocument()
    await act(async () => {})
    expect(card()).toBeNull()
    expect(screen.queryByText('down')).toBeNull()
  })
})

describe('DiaryDetailPage on this day', () => {
  const found = {
    kind: 'years',
    memories: [{
      id: 'm1', diary_id: 'diary-1', diary_name: 'Emma diary', entry_date: '2025-12-22', entry_end_date: null,
      title: 'First snow', photo_id: null, years_ago: 1,
    }],
  }

  it('shows the owner their own diary’s entries', async () => {
    ;(api.onThisDay.diary as jest.Mock).mockResolvedValue(found)
    render(<DiaryDetailPage />)
    expect(await screen.findByRole('link', { name: 'First snow 1 year ago' })).toHaveAttribute('href', '/entries/m1')
    expect(api.onThisDay.diary).toHaveBeenCalledWith('diary-1')
  })

  it('makes way while someone searches, and comes back after', async () => {
    ;(api.onThisDay.diary as jest.Mock).mockResolvedValue(found)
    ;(api.entries.search as jest.Mock).mockResolvedValue({ entries: [], more: false })
    render(<DiaryDetailPage />)
    await screen.findByRole('region', { name: 'On this day' })
    const box = screen.getByRole('searchbox', { name: 'Search this diary' })
    fireEvent.change(box, { target: { value: 'zoo' } })
    expect(await screen.findByText('No entries found')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'On this day' })).toBeNull()
    fireEvent.change(box, { target: { value: '' } })
    expect(screen.getByRole('region', { name: 'On this day' })).toBeInTheDocument()
    expect(api.onThisDay.diary).toHaveBeenCalledTimes(1)
  })

  it.each(['viewer', 'editor'])('leaves it to the Feed for a %s', async (role) => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ id: 'diary-1', name: 'Emma diary', role, owner_name: 'Sam' })
    render(<DiaryDetailPage />)
    await screen.findByText('Shared by Sam')
    await act(async () => {})
    expect(api.onThisDay.diary).not.toHaveBeenCalled()
  })
})

describe('DiaryDetailPage backfill status', () => {
  it('shows the note on a completed backfill that skipped events', async () => {
    await runBackfill(completedRun(NOTE))

    expect(screen.getByText(NOTE)).toBeInTheDocument()
    expect(screen.getByText('5 events · 2 new entries')).toBeInTheDocument()
    expect(screen.getByRole('note')).toHaveTextContent(NOTE)
  })

  it('shows nothing extra on a completed backfill with no note', async () => {
    await runBackfill(completedRun(null))

    expect(screen.getByText('5 events · 2 new entries')).toBeInTheDocument()
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
    expect(screen.queryByText(/couldn't be saved/)).not.toBeInTheDocument()
  })
})

function finishedScan(events: number, entries: number): ScanRun {
  return {
    id: 'scan-1',
    diary_id: 'diary-1',
    triggered_by: 'manual',
    started_at: '2026-11-14T10:00:00Z',
    completed_at: '2026-11-14T10:00:30Z',
    status: 'success',
    events_calendar: events,
    entries_created: entries,
    errors: null,
  }
}

async function runScan(run: ScanRun) {
  ;(api.diaries.triggerScan as jest.Mock).mockResolvedValue({ queued: true })
  ;(api.diaries.listScanRuns as jest.Mock).mockResolvedValue([run])
  render(<DiaryDetailPage />)
  const scan = await screen.findByRole('button', { name: 'Scan now' })
  await waitFor(() => expect(scan).not.toBeDisabled())
  fireEvent.click(scan)
  await screen.findByText('Scan complete')
}

describe('DiaryDetailPage scan status', () => {
  // A scan's drafts come from events it just fetched, evaluated after the run closes,
  // so "0 new entries" would be wrong while they are being made.
  it('says how many events were checked when the scan made no entries itself', async () => {
    await runScan(finishedScan(37, 0))

    expect(screen.getByText('37 events checked')).toBeInTheDocument()
    expect(screen.queryByText(/0 new entries/)).not.toBeInTheDocument()
  })

  it('counts new entries when the scan made some', async () => {
    await runScan(finishedScan(5, 2))

    expect(screen.getByText('5 events · 2 new entries')).toBeInTheDocument()
  })

  it('uses the singular for one event and one entry', async () => {
    await runScan(finishedScan(1, 1))

    expect(screen.getByText('1 event · 1 new entry')).toBeInTheDocument()
  })

  it('uses the singular for one event checked', async () => {
    await runScan(finishedScan(1, 0))

    expect(screen.getByText('1 event checked')).toBeInTheDocument()
  })
})

describe('DiaryDetailPage connect calendar', () => {
  it('a double tap makes one authorize call and disables the button', async () => {
    ;(api.diaries.getScanConfig as jest.Mock).mockResolvedValue({
      can_scan: true,
      calendar: 'none',
      scan_enabled: true,
      scan_interval_minutes: 60,
      last_scan_status: null,
      next_scan_after: null,
      consecutive_failures: 0,
    })
    ;(api.integrations.getGoogleAuthUrl as jest.Mock).mockResolvedValue({
      url: 'https://accounts.google.com/x',
    })
    render(<DiaryDetailPage />)
    const connect = await screen.findByRole('button', { name: 'Connect Google Calendar' })

    fireEvent.click(connect)
    fireEvent.click(connect)

    await waitFor(() => expect(navigateTo).toHaveBeenCalledWith('https://accounts.google.com/x'))
    expect(api.integrations.getGoogleAuthUrl).toHaveBeenCalledTimes(1)
    expect(connect).toBeDisabled()
  })

  it('lets the person try again after a failure', async () => {
    ;(api.diaries.getScanConfig as jest.Mock).mockResolvedValue({
      can_scan: true,
      calendar: 'none',
      scan_enabled: true,
      scan_interval_minutes: 60,
      last_scan_status: null,
      next_scan_after: null,
      consecutive_failures: 0,
    })
    ;(api.integrations.getGoogleAuthUrl as jest.Mock).mockRejectedValueOnce(new Error('nope'))
    render(<DiaryDetailPage />)
    const connect = await screen.findByRole('button', { name: 'Connect Google Calendar' })

    fireEvent.click(connect)
    await waitFor(() => expect(connect).not.toBeDisabled())
    fireEvent.click(connect)

    await waitFor(() => expect(api.integrations.getGoogleAuthUrl).toHaveBeenCalledTimes(2))
  })

  it('Connect works again after Back from Google restores the page from bfcache', async () => {
    ;(api.diaries.getScanConfig as jest.Mock).mockResolvedValue({
      can_scan: true,
      calendar: 'none',
      scan_enabled: true,
      scan_interval_minutes: 60,
      last_scan_status: null,
      next_scan_after: null,
      consecutive_failures: 0,
    })
    ;(api.integrations.getGoogleAuthUrl as jest.Mock).mockResolvedValue({
      url: 'https://accounts.google.com/x',
    })
    render(<DiaryDetailPage />)
    const connect = await screen.findByRole('button', { name: 'Connect Google Calendar' })
    fireEvent.click(connect)
    await waitFor(() => expect(navigateTo).toHaveBeenCalled())
    expect(connect).toBeDisabled()

    act(() => { window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: false })) })
    expect(connect).toBeDisabled()
    act(() => { window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true })) })
    expect(connect).not.toBeDisabled()
    fireEvent.click(connect)
    await waitFor(() => expect(api.integrations.getGoogleAuthUrl).toHaveBeenCalledTimes(2))
  })

})

describe('diary page: read-only plan', () => {
  it('shows the banner, disables the write controls and leaves Delete diary enabled', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue({
      id: 'diary-1', name: 'Emma diary', role: 'owner', owner_name: 'Me',
      plan: { tier: 'free', plan_name: 'Free', ai_drafts_limit: 5, ai_drafts_left: 2, resets_on: '2026-12-01', photos_per_entry: 1, read_only: true },
    })
    ;(api.entries.list as jest.Mock).mockResolvedValue([])
    ;(api.integrations.list as jest.Mock).mockResolvedValue([])
    render(<DiaryDetailPage />)
    expect(await screen.findByText('This diary is read-only on the Free plan. Upgrade, or delete another diary, to use it again.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Scan now' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Backfill' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'New entry' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Settings' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Delete diary' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'AI drafts: 2 of 5 left · resets Dec 1' })).toBeInTheDocument()
  })

  it('a Plus diary that is not read-only has no badge and enabled controls', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue({
      id: 'diary-1', name: 'Emma diary', role: 'owner', owner_name: 'Me',
      plan: { tier: 'plus', plan_name: 'Plus', ai_drafts_limit: null, ai_drafts_left: null, resets_on: '2026-12-01', photos_per_entry: null, read_only: false },
    })
    ;(api.entries.list as jest.Mock).mockResolvedValue([])
    ;(api.integrations.list as jest.Mock).mockResolvedValue([])
    render(<DiaryDetailPage />)
    expect(await screen.findByRole('link', { name: 'Settings' })).toBeInTheDocument()
    expect(screen.queryByText(/AI drafts:/)).not.toBeInTheDocument()
  })
})

describe('diary page: plan copy', () => {
  const freeDiary = {
    id: 'diary-1', name: 'Emma diary', role: 'owner', owner_name: 'Me',
    plan: { tier: 'free', plan_name: 'Free', ai_drafts_limit: 5, ai_drafts_left: 2, resets_on: '2026-12-01', photos_per_entry: 1, read_only: false, backfill: false, scan_past_days_max: 90 },
  }

  it('the AI detail text uses " · resets", like the badge', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue(freeDiary)
    ;(api.entries.list as jest.Mock).mockResolvedValue([])
    ;(api.integrations.list as jest.Mock).mockResolvedValue([])
    render(<DiaryDetailPage />)
    fireEvent.click(await screen.findByRole('button', { name: /AI drafts: 2 of 5 left/ }))
    expect(screen.getByText('2 of 5 left · resets Dec 1')).toBeInTheDocument()
    expect(screen.queryByText(/, resets/)).toBeNull()
  })

  it('a backfill refused with source backfill shows the plan copy, not the raw code', async () => {
    // A downgrade after the page loaded: the page still thinks Backfill is on.
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ ...freeDiary, plan: { ...freeDiary.plan, backfill: true } })
    ;(api.entries.list as jest.Mock).mockResolvedValue([])
    ;(api.integrations.list as jest.Mock).mockResolvedValue([])
    ;(api.diaries.triggerBackfill as jest.Mock).mockRejectedValue(
      new ApiError(403, 'tier_limit', 'tier_limit', { source: 'backfill' }),
    )
    render(<DiaryDetailPage />)
    const open = await screen.findByRole('button', { name: 'Backfill' })
    await waitFor(() => expect(open).not.toBeDisabled())
    fireEvent.click(open)
    fireEvent.change(screen.getByLabelText('From date'), { target: { value: '2026-05-01' } })
    fireEvent.change(screen.getByLabelText('To date'), { target: { value: '2026-05-14' } })
    fireEvent.click(screen.getByRole('button', { name: 'Start backfill' }))
    expect(await screen.findByText('Backfill is on Plus and Family. Free scans look back 90 days.')).toBeInTheDocument()
    expect(screen.queryByText(/tier_limit/)).toBeNull()
  })

  it('a scan refused with source backfill shows the plan copy', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue(freeDiary)
    ;(api.entries.list as jest.Mock).mockResolvedValue([])
    ;(api.integrations.list as jest.Mock).mockResolvedValue([])
    ;(api.diaries.triggerScan as jest.Mock).mockRejectedValue(
      new ApiError(403, 'tier_limit', 'tier_limit', { source: 'backfill' }),
    )
    render(<DiaryDetailPage />)
    const scan = await screen.findByRole('button', { name: 'Scan now' })
    await waitFor(() => expect(scan).not.toBeDisabled())
    fireEvent.click(scan)
    expect(await screen.findByText('Backfill is on Plus and Family. Free scans look back 90 days.')).toBeInTheDocument()
  })
})

describe('diary page: gray out what the API refuses', () => {
  const planOf = (over: Record<string, unknown>) => ({
    id: 'diary-1', name: 'Emma diary', role: 'owner', owner_name: 'Me',
    plan: { tier: 'free', plan_name: 'Free', ai_drafts_limit: 5, ai_drafts_left: 2, resets_on: '2026-12-01', photos_per_entry: 1, read_only: false, backfill: false, scan_past_days_max: 90, ...over },
  })
  const BACKFILL_NOTE = 'Backfill is on Plus and Family. Free scans look back 90 days.'

  it('read-only disables Connect Google Calendar', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue(planOf({ read_only: true }))
    ;(api.diaries.getScanConfig as jest.Mock).mockResolvedValue({
      can_scan: true, calendar: 'none', scan_enabled: true, scan_interval_minutes: 60,
      last_scan_status: null, next_scan_after: null, consecutive_failures: 0,
    })
    render(<DiaryDetailPage />)
    await screen.findByText(/read-only on the Free plan/)
    expect(screen.getByRole('button', { name: 'Connect Google Calendar' })).toBeDisabled()
  })

  it('Free: Backfill is grayed with the note and an Upgrade now link to /plans', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue(planOf({}))
    render(<DiaryDetailPage />)
    const btn = await screen.findByRole('button', { name: 'Backfill' })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Scan now' })).toBeEnabled())
    expect(btn).toBeDisabled()
    expect(document.getElementById(btn.getAttribute('aria-describedby')!)).toHaveTextContent(BACKFILL_NOTE)
    const upgrade = within(btn.parentElement!).getByRole('link', { name: 'Upgrade now' })
    expect(upgrade).toHaveAttribute('href', '/plans')
  })

  it('Free: a co-parent with edit access sees no Upgrade now under Backfill', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue(planOf({}))
    ;(api.diaries.getScanConfig as jest.Mock).mockResolvedValue({
      can_scan: false, calendar: null, scan_enabled: true, scan_interval_minutes: 60,
      last_scan_status: null, next_scan_after: null, consecutive_failures: 0,
    })
    render(<DiaryDetailPage />)
    const btn = await screen.findByRole('button', { name: 'Backfill' })
    await waitFor(() => expect(api.diaries.getScanConfig).toHaveBeenCalled())
    expect(btn).toBeDisabled()
    expect(within(btn.parentElement!).queryByRole('link', { name: 'Upgrade now' })).toBeNull()
    expect(screen.queryByText(BACKFILL_NOTE)).toBeNull()
  })

  it('Free: Past days has max 90, a typed 365 is sent as 90, and the note shows', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue(planOf({}))
    ;(api.diaries.triggerScan as jest.Mock).mockResolvedValue({ queued: true })
    render(<DiaryDetailPage />)
    const gear = await screen.findByRole('button', { name: 'Scan options' })
    await waitFor(() => expect(gear).toBeEnabled())
    fireEvent.click(gear)
    const past = screen.getByLabelText('Past days')
    expect(past).toHaveAttribute('max', '90')
    expect(screen.getAllByText(BACKFILL_NOTE).length).toBeGreaterThan(0)
    fireEvent.change(past, { target: { value: '365' } })
    fireEvent.click(screen.getByRole('button', { name: 'Run scan' }))
    await waitFor(() => expect(api.diaries.triggerScan).toHaveBeenCalledWith('diary-1', { past_days: 90, future_days: 90 }))
  })

  it('Plus: Backfill is enabled and Past days max is 3650 with no note', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue(planOf({ tier: 'plus', plan_name: 'Plus', backfill: true, scan_past_days_max: null }))
    render(<DiaryDetailPage />)
    const btn = await screen.findByRole('button', { name: 'Backfill' })
    await waitFor(() => expect(btn).toBeEnabled())
    fireEvent.click(screen.getByRole('button', { name: 'Scan options' }))
    expect(screen.getByLabelText('Past days')).toHaveAttribute('max', '3650')
    expect(screen.queryByText(BACKFILL_NOTE)).toBeNull()
  })
})

describe('diary page: New entry from Google Calendar needs a connected calendar', () => {
  const scanConfig = (calendar: string) => ({
    can_scan: true, calendar, scan_enabled: true, scan_interval_minutes: 60,
    last_scan_status: null, next_scan_after: null, consecutive_failures: 0,
  })
  const HINT = 'Connect Google Calendar to scan for new events, backfill past ones and make entries from your events.'

  it('is grayed with the hint when Calendar was never connected', async () => {
    ;(api.diaries.getScanConfig as jest.Mock).mockResolvedValue(scanConfig('none'))
    render(<DiaryDetailPage />)
    const button = await screen.findByRole('button', { name: 'New entry from Google Calendar' })
    await waitFor(() => expect(button).toBeDisabled())
    expect(button).toHaveAttribute('aria-describedby', 'calendar-hint')
    expect(screen.getByText(HINT)).toBeInTheDocument()
  })

  it('is grayed when the connection is lost', async () => {
    ;(api.diaries.getScanConfig as jest.Mock).mockResolvedValue(scanConfig('lost'))
    render(<DiaryDetailPage />)
    const button = await screen.findByRole('button', { name: 'New entry from Google Calendar' })
    await waitFor(() => expect(button).toBeDisabled())
  })

  it('is enabled when Calendar is connected', async () => {
    render(<DiaryDetailPage />)
    const button = await screen.findByRole('button', { name: 'New entry from Google Calendar' })
    await waitFor(() => expect(api.diaries.getScanConfig).toHaveBeenCalled())
    expect(button).not.toBeDisabled()
  })
})

describe('diary page: AI status', () => {
  function entry(id: string, over: Record<string, unknown> = {}) {
    return {
      id, diary_id: 'diary-1', entry_date: '2026-11-10', entry_end_date: null, title: null,
      body_markdown: null, status: 'draft', events: [], ai_status: null, ...over,
    }
  }

  beforeEach(() => jest.useFakeTimers())
  afterEach(() => jest.useRealTimers())

  async function tick(ms = 3000) {
    await act(async () => { await jest.advanceTimersByTimeAsync(ms) })
  }

  it('shows the badge on pending entries', async () => {
    ;(api.entries.list as jest.Mock).mockResolvedValue([entry('e1', { ai_status: 'queued' })])
    ;(api.entries.aiStatus as jest.Mock).mockResolvedValue({ e1: 'queued' })
    render(<DiaryDetailPage />)
    expect(await screen.findByText('Queued')).toBeInTheDocument()
  })

  it('polls while pending and refetches a finished entry', async () => {
    ;(api.entries.list as jest.Mock).mockResolvedValue([entry('e1', { ai_status: 'queued' })])
    ;(api.entries.aiStatus as jest.Mock)
      .mockResolvedValueOnce({ e1: 'writing' })
      .mockResolvedValue({})
    ;(api.entries.get as jest.Mock).mockResolvedValue(entry('e1', { title: 'Beach day' }))
    render(<DiaryDetailPage />)
    expect(await screen.findByText('AI is writing…')).toBeInTheDocument()
    await tick()
    await tick()
    expect(await screen.findByText('Beach day')).toBeInTheDocument()
    expect(screen.queryByTestId('ai-status')).toBeNull()
    expect(api.entries.get).toHaveBeenCalledTimes(1)
    expect(api.entries.get).toHaveBeenCalledWith('e1')
  })

  it('does not poll when nothing is pending', async () => {
    ;(api.entries.list as jest.Mock).mockResolvedValue([entry('e1')])
    render(<DiaryDetailPage />)
    await screen.findByText('(no title yet)')
    await tick()
    await tick()
    expect(api.entries.aiStatus).not.toHaveBeenCalled()
  })

  it('stops polling once nothing is pending any more', async () => {
    ;(api.entries.list as jest.Mock).mockResolvedValue([entry('e1', { ai_status: 'queued' })])
    ;(api.entries.aiStatus as jest.Mock).mockResolvedValue({})
    ;(api.entries.get as jest.Mock).mockResolvedValue(entry('e1', { title: 'Done' }))
    render(<DiaryDetailPage />)
    expect(await screen.findByText('Done')).toBeInTheDocument()
    await tick()
    await tick()
    expect(api.entries.aiStatus).toHaveBeenCalledTimes(1)
  })

  it('drops an entry that was deleted elsewhere', async () => {
    ;(api.entries.list as jest.Mock).mockResolvedValue([
      entry('e1', { title: 'Gone', ai_status: 'queued' }),
      entry('e2', { title: 'Old', ai_status: 'queued' }),
    ])
    ;(api.entries.aiStatus as jest.Mock).mockResolvedValue({})
    ;(api.entries.get as jest.Mock).mockImplementation(async (id: string) => {
      if (id === 'e1') throw new ApiError(404, 'Not found')
      return entry('e2', { title: 'Fresh' })
    })
    render(<DiaryDetailPage />)
    expect(await screen.findByText('Fresh')).toBeInTheDocument()
    expect(screen.queryByText('Gone')).toBeNull()
    expect(screen.queryByTestId('ai-status')).toBeNull()
    await tick()
    await tick()
    expect(api.entries.aiStatus).toHaveBeenCalledTimes(1)
  })

  it('one failed re-fetch does not freeze the others', async () => {
    ;(api.entries.list as jest.Mock).mockResolvedValue([
      entry('e1', { title: 'One', ai_status: 'queued' }),
      entry('e2', { title: 'Two', ai_status: 'queued' }),
    ])
    ;(api.entries.aiStatus as jest.Mock).mockResolvedValue({})
    ;(api.entries.get as jest.Mock).mockImplementation(async (id: string) => {
      if (id === 'e1') throw new ApiError(500, 'boom')
      return entry('e2', { title: 'Two done' })
    })
    render(<DiaryDetailPage />)
    expect(await screen.findByText('Two done')).toBeInTheDocument()
    expect(screen.getAllByTestId('ai-status')).toHaveLength(1)
    expect(screen.getByText('One')).toBeInTheDocument()
    const before = (api.entries.get as jest.Mock).mock.calls.filter(([id]) => id === 'e1').length
    await tick()
    const after = (api.entries.get as jest.Mock).mock.calls.filter(([id]) => id === 'e1').length
    expect(after).toBeGreaterThan(before)
  })

  it('stops polling after repeated failures', async () => {
    ;(api.entries.list as jest.Mock).mockResolvedValue([entry('e1', { ai_status: 'queued' })])
    ;(api.entries.aiStatus as jest.Mock).mockRejectedValue(new Error('down'))
    render(<DiaryDetailPage />)
    await screen.findByText('Queued')
    for (let i = 0; i < 5 + 2; i++) await tick()
    expect(api.entries.aiStatus).toHaveBeenCalledTimes(5)
  })

  it('after polling gives up, pending badges stop pretending', async () => {
    ;(api.entries.list as jest.Mock).mockResolvedValue([
      entry('e1', { ai_status: 'queued' }),
      entry('e2', { ai_status: 'writing' }),
    ])
    ;(api.entries.aiStatus as jest.Mock).mockRejectedValue(new Error('down'))
    render(<DiaryDetailPage />)
    expect(await screen.findByText('Queued')).toBeInTheDocument()
    for (let i = 0; i < 5 + 2; i++) await tick()
    const badges = screen.getAllByTestId('ai-status')
    expect(badges).toHaveLength(2)
    badges.forEach((b) => {
      expect(b).toHaveTextContent(/^Refresh to check$/)
      expect(b.querySelector('.spinner')).toBeNull()
    })
  })

  it('updates an entry loaded by load more', async () => {
    const first = Array.from({ length: 20 }, (_, i) => entry(`a${i}`, { title: `T${i}` }))
    ;(api.entries.list as jest.Mock).mockImplementation(async (_d: string, params: { cursor?: string }) =>
      params.cursor ? [entry('old', { ai_status: 'writing' })] : first,
    )
    ;(api.entries.aiStatus as jest.Mock).mockResolvedValueOnce({ old: 'queued' }).mockResolvedValue({})
    ;(api.entries.get as jest.Mock).mockResolvedValue(entry('old', { title: 'Old one' }))
    render(<DiaryDetailPage />)
    fireEvent.click(await screen.findByRole('button', { name: /load|older|more/i }))
    expect(await screen.findByText('Queued')).toBeInTheDocument()
    await tick()
    expect(await screen.findByText('Old one')).toBeInTheDocument()
    expect(api.entries.get).toHaveBeenCalledWith('old')
  })
})

describe('DiaryDetailPage roles', () => {
  const memberDiary = (role: string, extra: object = {}) => ({
    id: 'diary-1', name: 'Emma diary', role, owner_name: 'Sam', ...extra,
  })

  it('shows an owner the Share link and no Leave', async () => {
    render(<DiaryDetailPage />)
    expect(await screen.findByRole('link', { name: 'Share' })).toHaveAttribute('href', '/diaries/diary-1/sharing')
    expect(screen.queryByRole('button', { name: 'Leave diary' })).not.toBeInTheDocument()
    expect(screen.queryByText(/Shared by/)).not.toBeInTheDocument()
  })

  it('shows a viewer only the title, the byline and the entries', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue(memberDiary('viewer'))
    ;(api.diaries.getScanConfig as jest.Mock).mockResolvedValue({ can_scan: false, calendar: 'connected' })
    render(<DiaryDetailPage />)
    expect(await screen.findByText('Shared by Sam')).toBeInTheDocument()
    expect(screen.getByText('No entries shared yet.')).toBeInTheDocument()
    for (const name of ['Scan now', 'Backfill', 'New entry', 'Delete diary', 'All', 'Draft', 'Published', 'Auto-Creation Rules']) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    }
    for (const name of ['Settings', 'Photos', 'Deleted entries', 'Share']) {
      expect(screen.queryByRole('link', { name })).not.toBeInTheDocument()
    }
    expect(screen.getByRole('button', { name: 'Leave diary' })).toBeInTheDocument()
  })

  it('a viewer sees no published badge on entry cards, an editor does', async () => {
    ;(api.entries.list as jest.Mock).mockResolvedValue([
      { id: 'e1', status: 'published', entry_date: '2026-11-01', entry_end_date: null, title: 'First day', body_markdown: 'b', events: [] },
    ])
    ;(api.diaries.get as jest.Mock).mockResolvedValue(memberDiary('viewer'))
    const { unmount } = render(<DiaryDetailPage />)
    expect(await screen.findByText('First day')).toBeInTheDocument()
    expect(screen.queryByText('published')).not.toBeInTheDocument()
    unmount()
    ;(api.diaries.get as jest.Mock).mockResolvedValue(memberDiary('editor'))
    render(<DiaryDetailPage />)
    expect(await screen.findByText('First day')).toBeInTheDocument()
    expect(screen.getByText('published')).toBeInTheDocument()
  })

  it('a viewer still gets Load older entries', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue(memberDiary('viewer'))
    ;(api.entries.list as jest.Mock).mockResolvedValue(
      Array.from({ length: 20 }, (_, i) => ({
        id: `e${i}`, status: 'published', entry_date: '2026-11-01', entry_end_date: null,
        title: `T${i}`, body_markdown: 'b', events: [],
      })),
    )
    render(<DiaryDetailPage />)
    expect(await screen.findByRole('button', { name: 'Load older entries' })).toBeInTheDocument()
  })

  it('back on the page, an entry a viewer may no longer see is gone', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue(memberDiary('viewer'))
    const shown = (id: string) => ({
      id, status: 'published', entry_date: '2026-11-01', entry_end_date: null, title: `T-${id}`, body_markdown: 'b', events: [],
    })
    ;(api.entries.list as jest.Mock).mockResolvedValue([shown('b'), shown('a')])
    render(<DiaryDetailPage />)
    expect(await screen.findByText('T-b')).toBeInTheDocument()
    ;(api.entries.list as jest.Mock).mockResolvedValue([shown('a')])
    await act(async () => { document.dispatchEvent(new Event('visibilitychange')) })
    expect(screen.queryByText('T-b')).not.toBeInTheDocument()
    expect(screen.getByText('T-a')).toBeInTheDocument()
  })

  it('Load older entries starts again when the last entry shown is gone', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue(memberDiary('viewer'))
    const full = (from: string) => Array.from({ length: 20 }, (_, i) => ({
      id: `${from}${i}`, status: 'published', entry_date: '2026-11-01', entry_end_date: null,
      title: `${from}-${i}`, body_markdown: 'b', events: [],
    }))
    ;(api.entries.list as jest.Mock).mockResolvedValue(full('old'))
    render(<DiaryDetailPage />)
    const older = await screen.findByRole('button', { name: 'Load older entries' })
    ;(api.entries.list as jest.Mock)
      .mockRejectedValueOnce(new ApiError(400, 'invalid_cursor'))
      .mockResolvedValue(full('new'))
    fireEvent.click(older)
    expect(await screen.findByText('new-0')).toBeInTheDocument()
    expect(screen.queryByText('old-0')).not.toBeInTheDocument()
    expect(screen.queryByText('invalid_cursor')).not.toBeInTheDocument()
  })

  it('a private entry says "Just for us" to those who can edit', async () => {
    ;(api.entries.list as jest.Mock).mockResolvedValue([
      { id: 'e1', status: 'just_us', entry_date: '2026-11-01', entry_end_date: null, title: 'First day', body_markdown: 'b', events: [] },
    ])
    render(<DiaryDetailPage />)
    expect(await screen.findByText('Just for us')).toHaveClass('status-just_us')
  })

  it('an editor loses Settings and Delete diary but keeps the rest', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue(memberDiary('editor'))
    ;(api.diaries.getScanConfig as jest.Mock).mockResolvedValue({ can_scan: false, calendar: 'connected' })
    render(<DiaryDetailPage />)
    expect(await screen.findByText('Shared by Sam')).toBeInTheDocument()
    expect(screen.queryByText('Settings')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Delete diary' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'New entry' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Deleted entries' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Leave diary' })).toBeInTheDocument()
  })

  it('Leave diary confirms, removes me and goes to the diaries list', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue(memberDiary('viewer'))
    ;(api.sharing.remove as jest.Mock).mockResolvedValue(undefined)
    const confirm = jest.spyOn(window, 'confirm').mockReturnValue(true)
    render(<DiaryDetailPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Leave diary' }))
    expect(confirm).toHaveBeenCalledWith("Leave Emma diary? You'll need a new invite to see it again.")
    await waitFor(() => expect(api.sharing.remove).toHaveBeenCalledWith('diary-1', 'u1'))
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith('/diaries'))
    confirm.mockRestore()
  })

  it('shows the deletion notice to a member', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue(
      memberDiary('viewer', { deletion_notice: { owner_name: 'Sam', deletes_on: '2026-11-29T12:00:00Z', becomes_yours: false } }),
    )
    render(<DiaryDetailPage />)
    expect(await screen.findByText(/Sam is deleting their account\. Emma diary will be deleted on/)).toBeInTheDocument()
  })
})

describe('DiaryDetailPage wish lists', () => {
  it('links to the wish lists and shows Coming up only when it has rows', async () => {
    ;(api.wishLists.comingUp as jest.Mock).mockResolvedValue({
      wish_lists: [{ id: 'wl1', diary_id: 'diary-1', title: "Emma's 6th birthday", list_date: '2026-03-14', status: 'published', item_count: 2 }],
    })
    render(<DiaryDetailPage />)
    const row = await screen.findByRole('link', { name: "Wish list · Emma's 6th birthday · Sat 14 Mar" })
    expect(row).toHaveAttribute('href', '/diaries/diary-1/wish-lists/wl1')
    expect(screen.getByRole('link', { name: 'Wish lists' })).toHaveAttribute('href', '/diaries/diary-1/wish-lists')
    expect(screen.getByRole('link', { name: 'Invitations' })).toHaveAttribute('href', '/diaries/diary-1/invitations')
  })

  it('hides Coming up when it is empty', async () => {
    render(<DiaryDetailPage />)
    await screen.findByRole('link', { name: 'Wish lists' })
    expect(screen.queryByText('Coming up')).not.toBeInTheDocument()
  })
})

describe('diary page: guest photos', () => {
  const GP = { waiting: 2, first_delete_after: '2027-01-03' }
  const asRole = (role: string, extra: object = {}) =>
    (api.diaries.get as jest.Mock).mockResolvedValue({ id: 'diary-1', name: 'Emma diary', role, owner_name: 'Me', ...extra })

  it('diary_page_shows_links_for_managers_only', async () => {
    asRole('editor')
    const { unmount } = render(<DiaryDetailPage />)
    expect(await screen.findByRole('link', { name: 'Ask for photos' })).toHaveAttribute('href', '/diaries/diary-1/photo-requests')
    unmount()
    asRole('viewer')
    render(<DiaryDetailPage />)
    await screen.findByRole('link', { name: 'Invitations' })
    expect(screen.queryByRole('link', { name: 'Ask for photos' })).not.toBeInTheDocument()
  })

  it('waiting_banner_on_diary_page_and_list', async () => {
    asRole('owner', { guest_photos: GP })
    const { unmount } = render(<DiaryDetailPage />)
    const status = await screen.findByRole('status')
    expect(status).toHaveTextContent('2 photos from guests are waiting. The first is deleted Sun 3 Jan.')
    expect(within(status).getByRole('link', { name: 'Review' })).toHaveAttribute('href', '/photo-inbox?diary=diary-1')
    unmount()
    asRole('owner', { guest_photos: { waiting: 1, first_delete_after: '2027-01-03' } })
    const second = render(<DiaryDetailPage />)
    expect(await screen.findByRole('status')).toHaveTextContent('1 photo from guests is waiting. The first is deleted Sun 3 Jan.')
    second.unmount()
    asRole('owner', { guest_photos: null })
    render(<DiaryDetailPage />)
    await screen.findByRole('link', { name: 'Invitations' })
    expect(screen.queryByText(/from guests (is|are) waiting/)).not.toBeInTheDocument()
  })
})

describe('row 93: entry filter order', () => {
  // Andrew, 2026-12-07: "it defaults to showing 'all'. Can you default it to showing 'Published'?"
  it('reads Published, Draft, All, with Published selected when the page opens', async () => {
    render(<DiaryDetailPage />)
    const published = await screen.findByRole('button', { name: 'Published' })
    const draft = screen.getByRole('button', { name: 'Draft' })
    const all = screen.getByRole('button', { name: 'All' })
    const follows = (a: Node, b: Node) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
    expect(follows(published, draft)).toBe(true)
    expect(follows(draft, all)).toBe(true)
    expect(published).toHaveClass('btn-primary')
    expect(all).toHaveClass('btn-secondary')
  })

  it('asks only for published entries when the page opens', async () => {
    render(<DiaryDetailPage />)
    await screen.findByRole('button', { name: 'Published' })
    await waitFor(() => expect(api.entries.list as jest.Mock).toHaveBeenCalled())
    expect((api.entries.list as jest.Mock).mock.calls[0]).toEqual(['diary-1', { status: 'published' }])
  })

  // With Published first, an empty list no longer means the diary is empty: drafts may be waiting.
  it('an owner with nothing published is pointed at Draft, and still gets the ways to add entries', async () => {
    render(<DiaryDetailPage />)
    expect(await screen.findByText(/No published entries yet\. Drafts waiting for review are under Draft\./)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'set up auto-creation rules' })).toHaveAttribute('href', '/diaries/diary-1/rules')
    expect(screen.queryByText(/^No entries yet/)).not.toBeInTheDocument()
  })

  it('an editor with nothing published is pointed at Draft', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ id: 'diary-1', name: 'Emma diary', role: 'editor', owner_name: 'Sam' })
    ;(api.diaries.getScanConfig as jest.Mock).mockResolvedValue({ can_scan: false, calendar: 'connected' })
    render(<DiaryDetailPage />)
    expect(
      await screen.findByText('No published entries yet. Drafts waiting for review are under Draft, or create one manually.'),
    ).toBeInTheDocument()
  })

  it('an empty Draft list says no drafts are waiting', async () => {
    render(<DiaryDetailPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Draft' }))
    expect(await screen.findByText('No drafts waiting for review.')).toBeInTheDocument()
  })

  it('an empty All list keeps the first-time message', async () => {
    render(<DiaryDetailPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'All' }))
    expect(await screen.findByText(/^No entries yet\. Create one manually, pick from Google Calendar, or/)).toBeInTheDocument()
  })

  it('each button still filters', async () => {
    render(<DiaryDetailPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Published' }))
    await waitFor(() =>
      expect(api.entries.list as jest.Mock).toHaveBeenLastCalledWith('diary-1', { status: 'published' }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Draft' }))
    await waitFor(() =>
      expect(api.entries.list as jest.Mock).toHaveBeenLastCalledWith('diary-1', { status: 'draft' }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'All' }))
    await waitFor(() => expect(api.entries.list as jest.Mock).toHaveBeenLastCalledWith('diary-1', {}))
  })
})

// Row 100 (Andrew, 2026-12-07): the page opens on Published, so it says when drafts are new or
// being written. "Draft (N)" and the card count only drafts this person hasn't seen; opening the
// Draft list marks them seen (Andrew: "When I look at the Draft list").
describe('row 100: new drafts', () => {
  beforeEach(() => jest.useFakeTimers())
  afterEach(() => jest.useRealTimers())

  async function tick(ms: number) {
    await act(async () => { await jest.advanceTimersByTimeAsync(ms) })
  }

  it('the Draft button shows how many are new', async () => {
    ;(api.entries.draftSummary as jest.Mock).mockResolvedValue({ newDrafts: 3, writing: 0 })
    render(<DiaryDetailPage />)
    expect(await screen.findByRole('button', { name: 'Draft (3)' })).toBeInTheDocument()
  })

  it('says how many are new, and its button shows the drafts', async () => {
    ;(api.entries.draftSummary as jest.Mock).mockResolvedValue({ newDrafts: 2, writing: 0 })
    render(<DiaryDetailPage />)
    expect(await screen.findByText('2 new drafts to look at.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Review them' })).toHaveAttribute('href', '/diaries/diary-1/review')
    fireEvent.click(screen.getByRole('button', { name: 'Show drafts' }))
    await waitFor(() =>
      expect(api.entries.list as jest.Mock).toHaveBeenLastCalledWith('diary-1', { status: 'draft' }),
    )
    expect(api.entries.markDraftsSeen).toHaveBeenCalledWith('diary-1')
    // On the Draft list the drafts are on screen; the card would only repeat them.
    expect(screen.queryByText(/to look at\./)).not.toBeInTheDocument()
  })

  it('one new draft reads in the singular', async () => {
    ;(api.entries.draftSummary as jest.Mock).mockResolvedValue({ newDrafts: 1, writing: 0 })
    render(<DiaryDetailPage />)
    expect(await screen.findByText('1 new draft to look at.')).toBeInTheDocument()
  })

  it('opening the Draft list marks them seen first, then loads the list, and clears the number', async () => {
    ;(api.entries.draftSummary as jest.Mock).mockResolvedValue({ newDrafts: 3, writing: 0 })
    const order: string[] = []
    ;(api.entries.markDraftsSeen as jest.Mock).mockImplementation(async () => { order.push('seen') })
    ;(api.entries.list as jest.Mock).mockImplementation(async (_id: string, q: { status?: string }) => {
      order.push(`list:${q.status ?? 'all'}`)
      return []
    })
    render(<DiaryDetailPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Draft (3)' }))
    await waitFor(() => expect(order).toContain('list:draft'))
    expect(order.indexOf('seen')).toBeLessThan(order.indexOf('list:draft'))
    expect(screen.getByRole('button', { name: 'Draft' })).toBeInTheDocument()
  })

  it('still opens the Draft list if marking them seen fails', async () => {
    ;(api.entries.markDraftsSeen as jest.Mock).mockRejectedValue(new Error('down'))
    render(<DiaryDetailPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Draft' }))
    await waitFor(() =>
      expect(api.entries.list as jest.Mock).toHaveBeenLastCalledWith('diary-1', { status: 'draft' }),
    )
  })

  it('Published and All do not mark anything seen', async () => {
    render(<DiaryDetailPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'All' }))
    fireEvent.click(screen.getByRole('button', { name: 'Published' }))
    await tick(10)
    expect(api.entries.markDraftsSeen).not.toHaveBeenCalled()
  })

  it('says when the AI is writing', async () => {
    ;(api.entries.draftSummary as jest.Mock).mockResolvedValue({ newDrafts: 0, writing: 2 })
    render(<DiaryDetailPage />)
    expect(await screen.findByText('Writing 2 drafts…')).toBeInTheDocument()
  })

  it('shows nothing extra when nothing is new or being written', async () => {
    render(<DiaryDetailPage />)
    expect(await screen.findByRole('button', { name: 'Draft' })).toBeInTheDocument()
    expect(screen.queryByText(/to look at|Writing \d/)).not.toBeInTheDocument()
  })

  it('updates when the AI finishes, without a reload', async () => {
    ;(api.entries.draftSummary as jest.Mock)
      .mockResolvedValueOnce({ newDrafts: 1, writing: 1 })
      .mockResolvedValue({ newDrafts: 2, writing: 0 })
    render(<DiaryDetailPage />)
    expect(await screen.findByText('Writing 1 draft…')).toBeInTheDocument()
    await tick(3000)
    expect(await screen.findByRole('button', { name: 'Draft (2)' })).toBeInTheDocument()
    expect(screen.getByText('2 new drafts to look at.')).toBeInTheDocument()
    expect(screen.queryByText(/^Writing/)).not.toBeInTheDocument()
  })

  it('checks every 30 seconds when nothing is being written, so new drafts from a scan appear', async () => {
    render(<DiaryDetailPage />)
    await screen.findByRole('button', { name: 'Draft' })
    const before = (api.entries.draftSummary as jest.Mock).mock.calls.length
    await tick(3000)
    expect((api.entries.draftSummary as jest.Mock).mock.calls.length).toBe(before)
    await tick(30000)
    expect((api.entries.draftSummary as jest.Mock).mock.calls.length).toBeGreaterThan(before)
  })

  it('a viewer gets no count and no card', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ id: 'diary-1', name: 'Emma diary', role: 'viewer', owner_name: 'Sam' })
    ;(api.diaries.getScanConfig as jest.Mock).mockResolvedValue({ can_scan: false, calendar: 'connected' })
    ;(api.entries.draftSummary as jest.Mock).mockResolvedValue({ newDrafts: 3, writing: 1 })
    render(<DiaryDetailPage />)
    await screen.findByText('Shared by Sam')
    await tick(30000)
    expect(api.entries.draftSummary).not.toHaveBeenCalled()
    expect(screen.queryByText(/to look at|Writing/)).not.toBeInTheDocument()
  })
})

it('the Draft list offers to review the drafts, and brings the number on the bell down', async () => {
  const list = api.entries.list as jest.Mock
  list.mockResolvedValue([{ id: 'e1', status: 'draft', entry_date: '2026-11-01', entry_end_date: null, title: 'Pool', body_markdown: 'b', events: [] }])
  render(<DiaryDetailPage />)
  fireEvent.click(await screen.findByRole('button', { name: 'Draft' }))
  expect(await screen.findByRole('link', { name: 'Review them' })).toHaveAttribute('href', '/diaries/diary-1/review')
  expect(mockRefreshCount).toHaveBeenCalledTimes(1)
  list.mockReset().mockResolvedValue([])
})

describe('what is new in a shared diary (row 121)', () => {
  const asRole = (role: string) =>
    (api.diaries.get as jest.Mock).mockResolvedValue({ id: 'diary-1', name: 'Emma diary', role, owner_name: 'Sam' })

  it('opening it clears its count, once', async () => {
    asRole('viewer')
    ;(api.diaries.entriesSeen as jest.Mock).mockResolvedValue(undefined)
    render(<DiaryDetailPage />)
    await waitFor(() => expect(mockRefreshCount).toHaveBeenCalledTimes(1))
    expect(api.diaries.entriesSeen).toHaveBeenCalledTimes(1)
    expect(api.diaries.entriesSeen).toHaveBeenCalledWith('diary-1')
  })

  it('opening your own clears nothing: what is new shows in a box and on its entry (row 155)', async () => {
    asRole('owner')
    const entry = (id: string) => ({
      id, diary_id: 'diary-1', title: `Entry ${id}`, entry_date: '2026-12-12', entry_end_date: null,
      body_markdown: 'Text', status: 'published', events: [], talk: { reactions: 0, comments: 4 },
    })
    ;(api.entries.list as jest.Mock).mockResolvedValue([entry('a'), entry('b')])
    ;(api.talk.newIn as jest.Mock).mockResolvedValue({
      as_of: '2026-12-29T10:00:00Z',
      entries: [
        { entry_id: 'a', title: 'Entry a', entry_date: '2026-12-12', entry_end_date: null, comments: 2, reactions: 0 },
        { entry_id: 'far-down', title: 'First snow', entry_date: '2020-01-02', entry_end_date: null, comments: 0, reactions: 1 },
      ],
    })
    render(<DiaryDetailPage />)
    const box = await screen.findByRole('region', { name: 'New since you last looked' })
    expect(within(box).getByRole('link', { name: /First snow/ })).toHaveTextContent('1 new reaction')
    const card = (id: string) => screen.getAllByRole('link', { name: new RegExp(`Entry ${id}`) }).find((l) => !box.contains(l))!
    expect(card('a')).toHaveTextContent('2 new comments')
    expect(card('b')).not.toHaveTextContent('new')
    expect(api.diaries.entriesSeen).not.toHaveBeenCalled()
    expect(mockRefreshCount).not.toHaveBeenCalled()
    ;(api.entries.list as jest.Mock).mockResolvedValue([])
  })

  it.each(['viewer', 'editor'])('a diary shared with you (%s) has no such box', async (role) => {
    asRole(role)
    ;(api.diaries.entriesSeen as jest.Mock).mockResolvedValue(undefined)
    render(<DiaryDetailPage />)
    await screen.findByText('Emma diary')
    await act(async () => {})
    expect(api.talk.newIn).not.toHaveBeenCalled()
  })

  it('a count that cannot be cleared does not get in the way', async () => {
    asRole('viewer')
    ;(api.diaries.entriesSeen as jest.Mock).mockRejectedValue(new Error('down'))
    render(<DiaryDetailPage />)
    await screen.findByText('Emma diary')
    await act(async () => {})
    expect(screen.queryByText('down')).toBeNull()
  })
})

it('the list shows how many reacted and commented, only where someone did (row 122)', async () => {
  const entry = (id: string, talk: unknown) => ({
    id, diary_id: 'diary-1', title: `Entry ${id}`, entry_date: '2026-12-12', entry_end_date: null,
    body_markdown: 'Text', status: 'published', events: [], talk,
  })
  ;(api.entries.list as jest.Mock).mockResolvedValue([
    entry('a', { reactions: 3, comments: 1 }),
    entry('b', { reactions: 0, comments: 0 }),
    entry('c', null),
  ])
  render(<DiaryDetailPage />)
  expect(await screen.findByRole('link', { name: /Entry a/ })).toHaveTextContent('3 reactions · 1 comment')
  for (const id of ['b', 'c']) {
    expect(screen.getByRole('link', { name: new RegExp(`Entry ${id}`) })).not.toHaveTextContent(/reaction|comment/)
  }
})

describe('Month view link', () => {
  it.each(['owner', 'editor', 'viewer'])('is there for a diary\'s %s', async (role) => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ id: 'diary-1', name: 'Emma diary', role, owner_name: 'Me' })
    render(<DiaryDetailPage />)
    expect(await screen.findByRole('link', { name: 'Month view' })).toHaveAttribute('href', '/diaries/diary-1/calendar')
  })
})

describe('Search', () => {
  const hit = { id: 'e9', title: 'Zoo', entry_date: '2026-03-14', entry_end_date: null, status: 'published', snippet: 'At the zoo.' }
  // The words found are marked, so no single element holds the sentence; the link shows it whole.
  const result = async () => {
    const link = await screen.findByRole('link', { name: /At the zoo/ })
    expect(link).toHaveTextContent('At the zoo.')
    return link
  }
  const box = () => screen.findByRole('searchbox', { name: 'Search this diary' })

  it.each(['owner', 'editor', 'viewer'])('replaces the list, for a diary\'s %s', async (role) => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ id: 'diary-1', name: 'Emma diary', role, owner_name: 'Me' })
    ;(api.entries.search as jest.Mock).mockResolvedValue({ entries: [hit], more: false })
    render(<DiaryDetailPage />)
    fireEvent.change(await box(), { target: { value: 'zoo' } })
    expect(await result()).toBeInTheDocument()
    expect(api.entries.search).toHaveBeenCalledWith('diary-1', 'zoo')
    expect(screen.queryByRole('link', { name: 'Month view' })).not.toBeInTheDocument()
  })

  it('is there again on the way back from a result, and only then', async () => {
    ;(api.entries.search as jest.Mock).mockResolvedValue({ entries: [hit], more: false })
    const first = render(<DiaryDetailPage />)
    fireEvent.change(await box(), { target: { value: 'zoo' } })
    fireEvent.click(await result())
    first.unmount()
    const back = render(<DiaryDetailPage />)
    expect(await box()).toHaveValue('zoo')
    expect(await result()).toBeInTheDocument()
    back.unmount()
    render(<DiaryDetailPage />)
    expect(await box()).toHaveValue('')
  })

  it('gives way when the drafts are asked for', async () => {
    ;(api.entries.draftSummary as jest.Mock).mockResolvedValue({ newDrafts: 1, writing: 0 })
    ;(api.entries.search as jest.Mock).mockResolvedValue({ entries: [hit], more: false })
    render(<DiaryDetailPage />)
    fireEvent.change(await box(), { target: { value: 'zoo' } })
    await result()
    fireEvent.click(screen.getByRole('button', { name: 'Show drafts' }))
    expect(await screen.findByText('No drafts waiting for review.')).toBeInTheDocument()
    expect(await box()).toHaveValue('')
  })
})

describe('a draft that shares itself (row 169)', () => {
  const soon = { state: 'scheduled', reason: null, shares_at: new Date(Date.now() + 24 * 3600_000).toISOString(), people: 2 }
  const draft = {
    id: 'e1', entry_date: '2026-05-16', entry_end_date: null, title: 'Zoo', status: 'draft', review_version: 'v1',
    body_markdown: 'Lions.', events: [], photos: [{ id: 'p1' }], self_share: soon,
  }
  const running = { entry_id: 'e1', title: 'Zoo', diary_id: 'diary-1', diary_name: 'Emma diary', shares_at: soon.shares_at, people: 2 }

  it('has a banner at the top also while only Published is shown', async () => {
    ;(api.selfShares.list as jest.Mock).mockResolvedValueOnce({ entries: [running] })
    render(<DiaryDetailPage />)
    expect(await screen.findByRole('region', { name: 'About to be shared' })).toHaveTextContent(/'Zoo' will be shared with 2 people/)
  })

  it('says so on its badge instead of "draft", and can be shared at once', async () => {
    ;(api.entries.list as jest.Mock).mockResolvedValue([draft])
    ;(api.entries.publish as jest.Mock).mockResolvedValue({ ...draft, status: 'published', self_share: null })
    render(<DiaryDetailPage />)
    expect(await screen.findByText(/^Shares itself tomorrow at /)).toHaveClass('status-sharing')
    expect(screen.queryByText('draft')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Share now' }))
    await waitFor(() => expect(screen.queryByText(/^Shares itself/)).toBeNull())
    expect(api.entries.publish).toHaveBeenCalledWith('e1', 'everyone', 'v1')
  })

  it('kept as a draft, it is a plain draft again', async () => {
    ;(api.entries.list as jest.Mock).mockResolvedValue([draft])
    const kept = { state: 'waiting', reason: 'kept', shares_at: null, people: 2 }
    ;(api.entries.keepAsDraft as jest.Mock).mockResolvedValue(kept)
    ;(api.entries.get as jest.Mock).mockResolvedValue({ ...draft, self_share: kept })
    render(<DiaryDetailPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Keep as draft' }))
    expect(await screen.findByText('draft')).toHaveClass('status-draft')
    expect(screen.getByText('This stays a draft until you publish it.')).toBeInTheDocument()
  })

  it('changed meanwhile, it is not shared unread', async () => {
    ;(api.entries.list as jest.Mock).mockResolvedValue([draft])
    ;(api.entries.publish as jest.Mock).mockRejectedValue(new ApiError(409, 'draft_changed', 'draft_changed'))
    ;(api.entries.get as jest.Mock).mockResolvedValue({ ...draft, body_markdown: 'Tigers.' })
    render(<DiaryDetailPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Share now' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('It changed while this page was open, so it wasn’t shared. Read it first.')
    expect(screen.getByText('Tigers.')).toBeInTheDocument()
  })
})

describe('a draft that shares itself, later (row 169)', () => {
  const draft = {
    id: 'e1', entry_date: '2026-05-16', entry_end_date: null, title: 'Zoo', status: 'draft', review_version: 'v1',
    body_markdown: 'Lions.', events: [], photos: [],
    self_share: { state: 'waiting', reason: 'no_photo', shares_at: null, people: 2 },
  }
  const back = () => act(async () => { document.dispatchEvent(new Event('visibilitychange')) })

  it('back on the page, each draft says what is true now', async () => {
    ;(api.entries.list as jest.Mock).mockResolvedValue([draft])
    render(<DiaryDetailPage />)
    expect(await screen.findByText(/^Add a photo/)).toBeInTheDocument()
    ;(api.entries.list as jest.Mock).mockResolvedValue([{ ...draft, self_share: { ...draft.self_share, state: 'scheduled', reason: null } }])
    await back()
    expect(screen.getByText('Shares itself in about 24 hours')).toBeInTheDocument()
    ;(api.entries.list as jest.Mock).mockResolvedValue([{ ...draft, status: 'published', self_share: null }])
    await back()
    expect(screen.queryByText(/^Shares itself/)).toBeNull()
    expect(screen.getByText('published')).toBeInTheDocument()
  })

  it('pressed too late, its card says so', async () => {
    const scheduled = { ...draft, self_share: { ...draft.self_share, state: 'scheduled', reason: null } }
    ;(api.entries.list as jest.Mock).mockResolvedValue([scheduled])
    ;(api.entries.keepAsDraft as jest.Mock).mockRejectedValue(new ApiError(409, 'already_shared', 'already_shared'))
    ;(api.entries.get as jest.Mock).mockResolvedValue({ ...draft, status: 'published', self_share: null })
    render(<DiaryDetailPage />)
    const button = await screen.findByRole('button', { name: 'Keep as draft' })
    await act(async () => { fireEvent.click(button) })
    expect(await screen.findByText('published')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('Too late: it was shared a moment ago. You can still unpublish it.')
  })
})

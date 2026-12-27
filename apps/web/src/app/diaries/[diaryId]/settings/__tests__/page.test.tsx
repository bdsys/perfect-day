import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import DiarySettingsPage from '../page'
import { api, ApiError } from '@/lib/api'

const mockDiary = {
  id: 'diary-1',
  name: 'Emma diary',
  slug: 'emma-diary',
  timezone: 'America/Los_Angeles',
  subject_name: 'Emma',
  subject_relation: 'child',
  voice_override: null,
  tone_hint: 'warm, narrative',
  scan_interval_minutes: 60,
  scan_enabled: true,
  lat: null,
  lon: null,
  created_at: '2026-01-01T00:00:00Z',
  notifications_muted: false,
}

jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return {
    ...actual,
    api: {
      diaries: {
        get: jest.fn(),
        patch: jest.fn(),
        getCalendars: jest.fn(),
      },
      rules: { list: jest.fn() },
      specialDays: { childs: jest.fn(), turn: jest.fn() },
    },
  }
})
jest.mock('@/lib/feed-summary', () => ({ useFeedSummary: () => ({ refresh: jest.fn().mockResolvedValue(null) }) }))

jest.mock('@/lib/auth-context', () => ({
  useAuth: () => ({ user: { id: 'u1', email: 'a@b.com' }, loading: false }),
}))

const mockPush = jest.fn()
jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush, replace: jest.fn() }),
  useParams: () => ({ diaryId: 'diary-1' }),
}))

beforeEach(() => {
  jest.clearAllMocks()
  ;(api.diaries.get as jest.Mock).mockResolvedValue(mockDiary)
  ;(api.diaries.patch as jest.Mock).mockResolvedValue({ ...mockDiary, tone_hint: 'playful' })
  ;(api.rules.list as jest.Mock).mockResolvedValue([])
  ;(api.diaries.getCalendars as jest.Mock).mockResolvedValue({ calendar: 'none', max: 10, calendars: [] })
  ;(api.specialDays.childs as jest.Mock).mockResolvedValue({ days: [{ day: 'birthday', name: 'Their birthday', on: true }] })
})

describe('DiarySettingsPage — the child’s own days (row 140)', () => {
  const birthday = () => screen.queryByRole('checkbox', { name: 'Their birthday' })

  it('shows them under the birth date, as soon as there is one', async () => {
    render(<DiarySettingsPage />)
    const field = await screen.findByLabelText(/their birth date/i)
    expect(birthday()).toBeNull()
    fireEvent.change(field, { target: { value: '2023-03-14' } })
    expect(await screen.findByRole('group', { name: 'Suggest an entry on' })).toContainElement(birthday())
    fireEvent.click(screen.getByRole('button', { name: 'Myself' }))
    expect(birthday()).toBeNull()
  })

  it('a tick is saved for this diary at once, and leaves the form as typed', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ ...mockDiary, birth_date: '2023-03-14' })
    ;(api.specialDays.turn as jest.Mock).mockResolvedValue(undefined)
    render(<DiarySettingsPage />)
    fireEvent.change(await screen.findByLabelText('Name'), { target: { value: 'Typed' } })
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Their birthday' }))
    await waitFor(() => expect(birthday()).toBeEnabled())
    expect(birthday()).not.toBeChecked()
    expect((api.specialDays.turn as jest.Mock).mock.calls).toEqual([['birthday', false, 'diary-1']])
    expect(screen.getByLabelText('Name')).toHaveValue('Typed')
    expect(api.diaries.patch).not.toHaveBeenCalled()
  })

  it('a tick that was not saved goes back', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ ...mockDiary, birth_date: '2023-03-14' })
    ;(api.specialDays.turn as jest.Mock).mockRejectedValue(new Error('down'))
    render(<DiarySettingsPage />)
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Their birthday' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Couldn’t save that. Try again.')
    expect(birthday()).toBeChecked()
  })

  it('an editor gets their own choices and nothing else to change', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ ...mockDiary, role: 'editor', birth_date: null })
    render(<DiarySettingsPage />)
    expect(await screen.findByRole('checkbox', { name: 'Their birthday' })).toBeChecked()
    expect(screen.getByText('Only the diary owner can change the other settings.')).toBeInTheDocument()
    expect(screen.queryByLabelText('Name')).toBeNull()
  })

  it('a viewer gets none, and is asked for none', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ ...mockDiary, role: 'viewer' })
    render(<DiarySettingsPage />)
    expect(await screen.findByText('Only the diary owner can change these settings.')).toBeInTheDocument()
    expect(api.specialDays.childs).not.toHaveBeenCalled()
  })
})

describe('DiarySettingsPage — name rule text', () => {
  const NAME_TEXT = 'When a calendar event mentions "Emma", we\'ll start a draft for you. You can change this on the rules page.'
  const nameRule = { id: 'r1', source: 'auto_name', enabled: true, conditions_edited: false }

  async function loaded() {
    render(<DiarySettingsPage />)
    await screen.findByLabelText('Name')
  }

  it('shows the text while the name rule is on and not edited', async () => {
    ;(api.rules.list as jest.Mock).mockResolvedValue([{ id: 'r0', source: 'user' }, nameRule])
    await loaded()
    expect(await screen.findByText(NAME_TEXT)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText(/their name/i), { target: { value: 'Zoe Kim' } })
    expect(screen.getByText(/mentions "Zoe"/)).toBeInTheDocument()
  })

  it.each([
    ['no rules', []],
    ['only a user rule', [{ ...nameRule, source: 'user' }]],
    ['a disabled name rule', [{ ...nameRule, enabled: false }]],
    ['an edited name rule', [{ ...nameRule, conditions_edited: true }]],
  ])('hides the text with %s', async (_label, rules) => {
    ;(api.rules.list as jest.Mock).mockResolvedValue(rules)
    await loaded()
    await waitFor(() => expect(api.rules.list).toHaveBeenCalled())
    expect(screen.queryByText(/calendar event mentions/)).toBeNull()
  })

  it('hides the text and keeps working when the rules call fails (403 for non-owners)', async () => {
    ;(api.rules.list as jest.Mock).mockRejectedValue(new ApiError(403, 'forbidden', 'forbidden'))
    await loaded()
    await waitFor(() => expect(api.rules.list).toHaveBeenCalled())
    expect(screen.queryByText(/calendar event mentions/)).toBeNull()
    expect(screen.getByRole('button', { name: /save changes/i })).toBeEnabled()
  })
})

describe('DiarySettingsPage', () => {
  it('loads and pre-fills the form with the diary values', async () => {
    render(<DiarySettingsPage />)
    await waitFor(() => {
      expect(screen.getByLabelText('Name')).toBeInTheDocument()
    })
    expect((screen.getByLabelText('Name') as HTMLInputElement).value).toBe('Emma diary')
    expect((screen.getByLabelText(/their name/i) as HTMLInputElement).value).toBe('Emma')
    expect((screen.getByLabelText(/tone/i) as HTMLInputElement).value).toBe('warm, narrative')
    // My child button should be active
    expect(screen.getByRole('button', { name: /my child/i }).className).toMatch(/btn-primary/)
  })

  it('shows "Save changes" button', async () => {
    render(<DiarySettingsPage />)
    await waitFor(() => expect(screen.getByRole('button', { name: /save changes/i })).toBeInTheDocument())
  })

  it('calls api.diaries.patch and redirects on save', async () => {
    render(<DiarySettingsPage />)
    await waitFor(() => expect(screen.getByLabelText('Name')).toBeInTheDocument())

    fireEvent.change(screen.getByLabelText(/tone/i), { target: { value: 'playful' } })
    fireEvent.click(screen.getByRole('button', { name: /save changes/i }))

    await waitFor(() => expect(api.diaries.patch).toHaveBeenCalledTimes(1))
    expect(api.diaries.patch).toHaveBeenCalledWith(
      'diary-1',
      expect.objectContaining({ tone_hint: 'playful' })
    )
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith('/diaries/diary-1'))
  })

  it('renders a scan-enabled toggle', async () => {
    render(<DiarySettingsPage />)
    await waitFor(() => {
      expect(screen.getByRole('checkbox', { name: /scan enabled/i })).toBeInTheDocument()
    })
  })

  it('patches scan_enabled when toggled', async () => {
    render(<DiarySettingsPage />)
    await waitFor(() => expect(screen.getByRole('checkbox', { name: /scan enabled/i })).toBeInTheDocument())

    const toggle = screen.getByRole('checkbox', { name: /scan enabled/i })
    expect(toggle).toBeChecked()
    fireEvent.click(toggle)

    await waitFor(() => expect(api.diaries.patch).toHaveBeenCalledWith('diary-1', { scan_enabled: false }))
  })

  it('has a back link to the diary detail', async () => {
    render(<DiarySettingsPage />)
    await waitFor(() => expect(screen.getByRole('link', { name: /diary/i })).toBeInTheDocument())
    const back = screen.getByRole('link', { name: /diary/i })
    expect(back).toHaveAttribute('href', '/diaries/diary-1')
  })

  it('a save refused as diary_read_only shows the read-only copy, never the raw code', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue({
      ...mockDiary,
      plan: { tier: 'free', plan_name: 'Free', ai_drafts_limit: 5, ai_drafts_left: 2, resets_on: '2026-12-01', photos_per_entry: 1, read_only: true, backfill: false, scan_past_days_max: 90 },
    })
    ;(api.diaries.patch as jest.Mock).mockRejectedValue(
      new ApiError(403, 'tier_limit', 'tier_limit', { source: 'diary_read_only' }),
    )
    render(<DiarySettingsPage />)
    await waitFor(() => expect(screen.getByLabelText('Name')).toBeInTheDocument())
    fireEvent.click(screen.getByRole('button', { name: /save changes/i }))
    expect(await screen.findByText(/This diary is read-only on the Free plan/)).toBeInTheDocument()
    expect(screen.queryByText(/tier_limit/)).toBeNull()
  })
})

describe('DiarySettingsPage — birth date', () => {
  it('shows the stored one, and the API’s refusal in words', async () => {
    ;(api.diaries.get as jest.Mock).mockResolvedValue({ ...mockDiary, birth_date: '2023-03-14' })
    ;(api.diaries.patch as jest.Mock).mockRejectedValue(new ApiError(422, 'birth_date_in_future', 'birth_date_in_future'))
    render(<DiarySettingsPage />)
    expect(await screen.findByLabelText(/their birth date/i)).toHaveValue('2023-03-14')
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    expect(await screen.findByText('The birth date can’t be after today.')).toBeInTheDocument()
  })
})

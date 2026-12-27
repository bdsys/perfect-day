import { render, screen, waitFor, fireEvent, act } from '@testing-library/react'
import CalendarPickPage from '../page'
import { api } from '@/lib/api'

jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return {
    ...actual,
    api: {
      diaries: { getScanConfig: jest.fn() },
      calendarEvents: { list: jest.fn(), createFromEvent: jest.fn() },
    },
  }
})

// One user object, as the real auth context keeps it between renders.
const mockUser = { id: 'u1', email: 'a@b.com' }
jest.mock('@/lib/auth-context', () => ({
  useAuth: () => ({ user: mockUser, loading: false }),
}))

jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn() }),
  useParams: () => ({ diaryId: 'diary-1' }),
}))

const scanConfig = (calendar: string) => ({
  can_scan: true, calendar, scan_enabled: true, scan_interval_minutes: 60,
  last_scan_status: null, next_scan_after: null, consecutive_failures: 0,
})

beforeEach(() => {
  jest.clearAllMocks()
  ;(api.calendarEvents.list as jest.Mock).mockResolvedValue([])
})

describe('calendar pick page', () => {
  it('says Calendar is not connected, links back to the diary, and loads no events', async () => {
    ;(api.diaries.getScanConfig as jest.Mock).mockResolvedValue(scanConfig('none'))
    render(<CalendarPickPage />)
    expect(await screen.findByText(/Google Calendar isn.t connected/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Back to the diary/ })).toHaveAttribute('href', '/diaries/diary-1')
    expect(api.calendarEvents.list).not.toHaveBeenCalled()
  })

  it('shows the month and loads events when Calendar is connected', async () => {
    ;(api.diaries.getScanConfig as jest.Mock).mockResolvedValue(scanConfig('connected'))
    render(<CalendarPickPage />)
    await waitFor(() => expect(api.calendarEvents.list).toHaveBeenCalled())
    expect(screen.queryByText(/Google Calendar isn.t connected/)).not.toBeInTheDocument()
  })

  it('asks for the whole month, also when the list is refreshed', async () => {
    const now = new Date()
    const noon = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-15T12:00:00`
    ;(api.diaries.getScanConfig as jest.Mock).mockResolvedValue(scanConfig('connected'))
    ;(api.calendarEvents.list as jest.Mock).mockResolvedValue([
      { id: 'ev-1', summary: 'Swim', occurred_at: noon, start: { dateTime: noon }, end: {}, attendees: [] },
    ])
    ;(api.calendarEvents.createFromEvent as jest.Mock).mockRejectedValue(new Error('event_already_attached'))
    const { container } = render(<CalendarPickPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Swim' }))
    fireEvent.click(container.querySelector('.entry-card')!)
    await waitFor(() => expect(api.calendarEvents.list).toHaveBeenCalledTimes(2))
    for (const call of (api.calendarEvents.list as jest.Mock).mock.calls) {
      expect(call[1]).toEqual(expect.objectContaining({ attached: false, limit: 1000 }))
    }
  })

  it('labels an event marked private in Google, which can still be picked', async () => {
    const now = new Date()
    const noon = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-15T12:00:00`
    const event = { occurred_at: noon, start: { dateTime: noon }, end: {}, attendees: [], location: '' }
    ;(api.diaries.getScanConfig as jest.Mock).mockResolvedValue(scanConfig('connected'))
    ;(api.calendarEvents.list as jest.Mock).mockResolvedValue([
      { ...event, id: 'ev-1', summary: 'Clinic', private: true },
      { ...event, id: 'ev-2', summary: 'Swim', private: false },
    ])
    render(<CalendarPickPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Clinic' }))
    const clinic = screen.getByRole('button', { name: /Clinic.*Private in Google/ })
    expect(screen.getAllByText('Private in Google')).toHaveLength(1)
    fireEvent.click(clinic)
    await waitFor(() => expect(api.calendarEvents.createFromEvent).toHaveBeenCalledWith(expect.anything(), 'ev-1'))
  })

  it('row 61: moving to the next month shows Loading, then that month', async () => {
    ;(api.diaries.getScanConfig as jest.Mock).mockResolvedValue(scanConfig('connected'))
    render(<CalendarPickPage />)
    const next = await screen.findByRole('button', { name: '→' })
    let answer!: (v: unknown[]) => void
    ;(api.calendarEvents.list as jest.Mock).mockReturnValueOnce(new Promise((res) => { answer = res }))
    fireEvent.click(next)
    expect(screen.getByText('Loading…')).toBeInTheDocument()
    expect(api.calendarEvents.list).toHaveBeenCalledTimes(2)
    await act(async () => { answer([]) })
    expect(screen.queryByText('Loading…')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '←' })).toBeInTheDocument()
  })
})

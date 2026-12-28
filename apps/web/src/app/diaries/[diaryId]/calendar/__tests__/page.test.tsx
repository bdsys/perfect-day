import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import MonthViewPage from '../page'
import { api, type DiaryMonth, type FoundEntry } from '@/lib/api'

jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: { entries: { month: jest.fn() } },
}))

jest.mock('@/components/AppHeader', () => ({
  __esModule: true,
  default: ({ back }: { back?: { href: string; label: string } }) => <a href={back?.href}>{back?.label}</a>,
}))

jest.mock('@/lib/auth-context', () => {
  const value = { user: { id: 'u1', email: 'a@b.com' }, loading: false }
  return { useAuth: () => value }
})

let mockQuery = ''
jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn() }),
  useParams: () => ({ diaryId: 'd1' }),
  useSearchParams: () => new URLSearchParams(mockQuery),
}))

const monthOf = api.entries.month as jest.Mock

function entry(id: string, day: string, more: Partial<FoundEntry> = {}): FoundEntry {
  return { id, title: `Title ${id}`, entry_date: day, entry_end_date: null, status: 'published', ...more }
}

function answer(month: string, entries: FoundEntry[], more: Partial<DiaryMonth> = {}): DiaryMonth {
  return { month, first_month: '2026-01', last_month: '2026-03', months: ['2026-01', '2026-03'], entries, ...more }
}

beforeEach(() => {
  mockQuery = ''
  monthOf.mockReset()
  window.history.replaceState(null, '', '/diaries/d1/calendar')
})

const cell = (name: RegExp | string) => screen.getByRole('cell', { name })

describe('Month view', () => {
  it('opens on the month the server picks, with each day under its weekday', async () => {
    monthOf.mockResolvedValue(answer('2026-03', [entry('a', '2026-03-14')]))
    render(<MonthViewPage />)

    const table = await screen.findByRole('table', { name: 'March 2026' })
    expect(monthOf).toHaveBeenCalledWith('d1', null)
    expect(within(table).getAllByRole('columnheader').map((h) => h.textContent)).toEqual([
      'Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat',
    ])
    // 1 March 2026 is a Sunday, 14 March a Saturday; 31 days in 5 rows and a header.
    const rows = within(table).getAllByRole('row')
    expect(rows).toHaveLength(6)
    expect(rows[2].lastChild).toHaveTextContent('14')
    expect(within(table).getAllByRole('cell').filter((c) => c.textContent)).toHaveLength(31)
    expect(screen.getByRole('status')).toHaveTextContent('1 entry in March 2026')
  })

  it('a day with one entry links to it; days without entries take no tap or Tab stop', async () => {
    monthOf.mockResolvedValue(answer('2026-03', [entry('a', '2026-03-14')]))
    render(<MonthViewPage />)
    const table = await screen.findByRole('table')
    const links = within(table).getAllByRole('link')
    expect(links).toHaveLength(1)
    expect(links[0]).toHaveAccessibleName('Saturday, March 14, 2026: Title a')
    expect(links[0]).toHaveAttribute('href', '/entries/a?month=2026-03')
    expect(within(table).queryAllByRole('button')).toEqual([])
  })

  it('says a draft is one, and names an entry without a title', async () => {
    monthOf.mockResolvedValue(answer('2026-03', [entry('a', '2026-03-02', { title: null, status: 'draft' })]))
    render(<MonthViewPage />)
    expect(await screen.findByRole('link', { name: 'Monday, March 2, 2026: (no title yet), draft' })).toBeInTheDocument()
    expect(screen.getByText('Draft')).toBeInTheDocument()
  })

  it('has no draft key when there are no drafts, as for every viewer', async () => {
    monthOf.mockResolvedValue(answer('2026-03', [entry('a', '2026-03-02')]))
    render(<MonthViewPage />)
    await screen.findByRole('table')
    expect(screen.queryByText('Draft')).not.toBeInTheDocument()
  })

  it('marks every day of an entry over several days, and only those in this month', async () => {
    const trip = entry('t', '2026-02-27', { entry_end_date: '2026-03-02' })
    monthOf.mockResolvedValue(answer('2026-03', [trip]))
    render(<MonthViewPage />)
    await screen.findByRole('table')
    expect(screen.getAllByRole('link', { name: /Title t/ }).map((l) => l.getAttribute('aria-label'))).toEqual([
      'Sunday, March 1, 2026: Title t',
      'Monday, March 2, 2026: Title t',
    ])
  })

  it('back on the page, an entry that is gone is taken away, and a failure changes nothing', async () => {
    monthOf.mockResolvedValue(answer('2026-03', [entry('a', '2026-03-14')]))
    render(<MonthViewPage />)
    await screen.findByRole('link', { name: /Title a/ })
    const back = () => act(async () => { document.dispatchEvent(new Event('visibilitychange')) })
    monthOf.mockRejectedValueOnce(new Error('down'))
    await back()
    expect(screen.getByRole('link', { name: /Title a/ })).toBeInTheDocument()
    monthOf.mockResolvedValueOnce(answer('2026-03', []))
    await back()
    expect(monthOf).toHaveBeenLastCalledWith('d1', '2026-03')
    expect(screen.queryByRole('link', { name: /Title a/ })).toBeNull()
  })

  it('labels an entry that is just for the owner and editors in a day\'s list', async () => {
    monthOf.mockResolvedValue(answer('2026-03', [entry('a', '2026-03-14', { status: 'just_us' }), entry('b', '2026-03-14')]))
    render(<MonthViewPage />)
    fireEvent.click(await screen.findByRole('button', { name: /March 14/ }))
    expect(screen.getByRole('link', { name: /Title a/ })).toHaveTextContent('Just for us')
    expect(screen.getByRole('link', { name: /Title b/ })).not.toHaveTextContent('Just for us')
  })

  it('a day with several opens a list of them, moves focus there, and closes again', async () => {
    monthOf.mockResolvedValue(
      answer('2026-03', [entry('a', '2026-03-14'), entry('b', '2026-03-14', { status: 'draft' })]),
    )
    render(<MonthViewPage />)
    const day = await screen.findByRole('button', { name: 'Saturday, March 14, 2026: 2 entries, 1 draft' })
    expect(day).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(day)
    expect(day).toHaveAttribute('aria-expanded', 'true')

    const list = screen.getByRole('region', { name: 'Saturday, March 14, 2026' })
    expect(within(list).getByRole('heading')).toHaveFocus()
    const links = within(list).getAllByRole('link')
    expect(links.map((l) => l.getAttribute('href'))).toEqual(['/entries/a?month=2026-03', '/entries/b?month=2026-03'])
    expect(links[0]).not.toHaveTextContent('draft')
    expect(links[1]).toHaveTextContent('draft')

    fireEvent.click(day)
    expect(screen.queryByRole('region')).not.toBeInTheDocument()
  })

  it('moves a month at a time, between the first and the last, and keeps it in the address', async () => {
    monthOf.mockImplementation((_d: string, m: string | null) => Promise.resolve(answer(m ?? '2026-03', [])))
    render(<MonthViewPage />)
    await screen.findByRole('table', { name: 'March 2026' })
    const next = screen.getByRole('button', { name: 'Next month' })
    const previous = screen.getByRole('button', { name: 'Previous month' })
    expect(next).toHaveAttribute('aria-disabled', 'true')
    fireEvent.click(next)
    expect(monthOf).toHaveBeenCalledTimes(1)

    fireEvent.click(previous)
    expect(await screen.findByText('No entries in February 2026')).toBeInTheDocument()
    expect(monthOf).toHaveBeenLastCalledWith('d1', '2026-02')
    expect(window.location.search).toBe('?month=2026-02')
    fireEvent.click(previous)
    await screen.findByText('No entries in January 2026')
    expect(previous).toHaveAttribute('aria-disabled', 'true')
    expect(next).toHaveAttribute('aria-disabled', 'false')
  })

  it('crosses a year both ways', async () => {
    mockQuery = 'month=2026-01'
    monthOf.mockImplementation((_d: string, m: string) =>
      Promise.resolve(answer(m, [], { first_month: '2025-11', last_month: '2026-02' })))
    render(<MonthViewPage />)
    await screen.findByText('No entries in January 2026')
    fireEvent.click(screen.getByRole('button', { name: 'Previous month' }))
    await screen.findByText('No entries in December 2025')
    fireEvent.click(screen.getByRole('button', { name: 'Next month' }))
    await screen.findByText('No entries in January 2026')
  })

  it('opens the month in the address, so Back from an entry returns to it; ignores nonsense', async () => {
    mockQuery = 'month=2026-01'
    monthOf.mockResolvedValue(answer('2026-01', []))
    const { unmount } = render(<MonthViewPage />)
    await screen.findByRole('table', { name: 'January 2026' })
    expect(monthOf).toHaveBeenLastCalledWith('d1', '2026-01')
    unmount()
    mockQuery = 'month=2026-13'
    render(<MonthViewPage />)
    await screen.findByRole('table')
    expect(monthOf).toHaveBeenLastCalledWith('d1', null)
  })

  it('jumps to any month with an entry, newest first', async () => {
    const months = ['2024-07', '2025-12', '2026-03']
    monthOf.mockImplementation((_d: string, m: string | null) =>
      Promise.resolve(answer(m ?? '2026-03', [], { first_month: '2024-07', months })))
    render(<MonthViewPage />)
    const jump = await screen.findByRole('combobox', { name: 'Go to month' })
    expect(within(jump).getAllByRole('option').map((o) => o.textContent)).toEqual(['March 2026', 'December 2025', 'July 2024'])
    fireEvent.change(jump, { target: { value: '2024-07' } })
    await screen.findByText('No entries in July 2024')
    // A month between two of them is still what the box shows.
    fireEvent.click(screen.getByRole('button', { name: 'Next month' }))
    await screen.findByText('No entries in August 2024')
    expect(jump).toHaveValue('2024-08')
  })

  it('never shows one month its neighbour\'s entries while loading, or when answers cross', async () => {
    let slow: (m: DiaryMonth) => void = () => {}
    monthOf
      .mockResolvedValueOnce(answer('2026-03', [entry('a', '2026-03-14')]))
      .mockImplementationOnce(() => new Promise((r) => { slow = r }))
      .mockResolvedValueOnce(answer('2026-01', [entry('j', '2026-01-05')]))
    render(<MonthViewPage />)
    await screen.findByRole('link', { name: /Title a/ })
    fireEvent.click(screen.getByRole('button', { name: 'Previous month' }))
    expect(screen.getByRole('table', { name: 'February 2026' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Title/ })).not.toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Loading…')
    fireEvent.click(screen.getByRole('button', { name: 'Previous month' }))
    await screen.findByRole('link', { name: /Title j/ })
    await act(async () => slow(answer('2026-02', [entry('f', '2026-02-05')])))
    expect(screen.getByRole('table', { name: 'January 2026' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Title j/ })).toBeInTheDocument()
  })

  it('says so when a month fails to load, instead of calling it empty, and tries again', async () => {
    monthOf.mockRejectedValueOnce(new Error('boom')).mockResolvedValue(answer('2026-03', []))
    render(<MonthViewPage />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load this month.')
    expect(screen.queryByText(/^No entries/)).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await screen.findByText('No entries in March 2026')
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument())
  })

  it('an empty diary shows the month, no way to leave it, and that there is nothing yet', async () => {
    monthOf.mockResolvedValue(answer('2026-03', [], { first_month: null, last_month: null, months: [] }))
    render(<MonthViewPage />)
    await screen.findByText('No entries in March 2026')
    for (const name of ['Previous month', 'Next month']) {
      expect(screen.getByRole('button', { name })).toHaveAttribute('aria-disabled', 'true')
    }
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
    expect(cell('31')).toBeInTheDocument()
  })
})

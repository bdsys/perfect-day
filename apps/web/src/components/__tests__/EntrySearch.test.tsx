import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { useState } from 'react'
import { EntrySearch, rememberedSearch } from '../EntrySearch'
import { api, ApiError, type EntrySearchResult, type SearchHit } from '@/lib/api'

jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: { entries: { search: jest.fn() } },
}))

const search = api.entries.search as jest.Mock

function hit(id: string, more: Partial<SearchHit> = {}): SearchHit {
  return {
    id, title: `Title ${id}`, entry_date: '2026-03-14', entry_end_date: null, status: 'published',
    snippet: `…words of ${id}…`, ...more,
  }
}
const found = (entries: SearchHit[], more = false): EntrySearchResult => ({ entries, more })

function Harness({ start = '' }: { start?: string }) {
  const [query, setQuery] = useState(start)
  return <EntrySearch diaryId="d1" query={query} onQuery={setQuery}><p>The usual list</p></EntrySearch>
}

const box = () => screen.getByRole('searchbox', { name: 'Search this diary' })
const type = (value: string) => fireEvent.change(box(), { target: { value } })
const settle = (ms = 300) => act(async () => { await jest.advanceTimersByTimeAsync(ms) })

beforeEach(() => {
  jest.useFakeTimers()
  search.mockReset()
})
afterEach(() => jest.useRealTimers())

it('shows the usual list until two characters are typed, and again once cleared', async () => {
  search.mockResolvedValue(found([hit('a')]))
  render(<Harness />)
  type('z')
  await settle()
  expect(screen.getByText('The usual list')).toBeInTheDocument()
  expect(search).not.toHaveBeenCalled()
  type('zo')
  expect(screen.queryByText('The usual list')).not.toBeInTheDocument()
  await settle()
  expect(screen.getByRole('link')).toBeInTheDocument()
  type('')
  expect(screen.getByText('The usual list')).toBeInTheDocument()
  expect(screen.queryByRole('link')).not.toBeInTheDocument()
})

it('asks once typing stops, for what is in the box then', async () => {
  search.mockResolvedValue(found([]))
  render(<Harness />)
  type('zo')
  await settle(200)
  type(' zoo ')
  await settle(299)
  expect(search).not.toHaveBeenCalled()
  await settle(1)
  expect(search.mock.calls).toEqual([['d1', 'zoo']])
})

it('lists each result with its day, title, words and draft mark, linked to the entry', async () => {
  search.mockResolvedValue(
    found([hit('a'), hit('b', { title: null, status: 'draft', entry_end_date: '2026-03-15', snippet: '' })]),
  )
  render(<Harness start="zoo" />)
  await settle()
  const [a, b] = screen.getAllByRole('link')
  expect(a).toHaveAttribute('href', '/entries/a')
  expect(a).toHaveTextContent('Saturday, March 14, 2026Title a…words of a…')
  expect(within(a).queryByText('draft')).not.toBeInTheDocument()
  expect(b).toHaveTextContent('Saturday, March 14, 2026 – Sunday, March 15, 2026(no title yet)draft')
  expect(screen.getByRole('status')).toHaveTextContent('2 entries found')
})

it('says when nothing is found, and when there is more than it shows', async () => {
  search.mockResolvedValueOnce(found([])).mockResolvedValueOnce(found([hit('a')], true))
  render(<Harness start="zoo" />)
  await settle()
  expect(screen.getByRole('status')).toHaveTextContent('No entries found')
  type('zoos')
  await settle()
  expect(screen.getByRole('status')).toHaveTextContent('The newest 1 are shown. Add another word to narrow it down.')
})

it('a slow answer to an earlier search never replaces a later one', async () => {
  let slow: (r: EntrySearchResult) => void = () => {}
  search.mockImplementationOnce(() => new Promise((r) => { slow = r })).mockResolvedValueOnce(found([hit('late')]))
  render(<Harness start="zo" />)
  await settle()
  expect(screen.getByRole('status')).toHaveTextContent('Searching…')
  type('zoo')
  await settle()
  await act(async () => slow(found([hit('early')])))
  expect(screen.getByRole('link')).toHaveAttribute('href', '/entries/late')
})

it('says so when the search fails, never that nothing was found', async () => {
  search.mockRejectedValueOnce(new Error('offline')).mockRejectedValueOnce(new ApiError(429, 'slow down'))
  render(<Harness start="zoo" />)
  await settle()
  expect(screen.getByRole('alert')).toHaveTextContent("Search isn't working right now. Try again in a minute.")
  expect(screen.queryByText('No entries found')).not.toBeInTheDocument()
  type('zoos')
  await settle()
  expect(screen.getByRole('alert')).toBeInTheDocument()
})

it('Enter does not reload the page or put the words in the address', async () => {
  search.mockResolvedValue(found([]))
  render(<Harness start="zoo" />)
  expect(fireEvent.submit(screen.getByRole('search'))).toBe(false)
  await settle()
  expect(window.location.href).not.toContain('zoo')
  expect(box()).toHaveAttribute('autocomplete', 'off')
  expect(box()).toHaveAttribute('maxlength', '200')
})

it('remembers the search when a result is opened, for that diary only and not in browser storage', async () => {
  search.mockResolvedValue(found([hit('a')]))
  render(<Harness start="zoo" />)
  await settle()
  expect(rememberedSearch('d1')).toBe('')
  fireEvent.click(screen.getByRole('link'))
  expect(rememberedSearch('d1')).toBe('zoo')
  expect(rememberedSearch('d2')).toBe('')
  expect(JSON.stringify({ ...sessionStorage }) + JSON.stringify({ ...localStorage })).not.toContain('zoo')
})

it('labels an entry that is just for the owner and editors', async () => {
  search.mockResolvedValue(found([hit('a', { status: 'just_us' })]))
  render(<Harness start="zoo" />)
  await settle()
  expect(screen.getByRole('link')).toHaveTextContent('Just for us')
})

it('back on the page, a result that is gone is taken away, and a failure changes nothing', async () => {
  search.mockResolvedValue(found([hit('a'), hit('b')]))
  render(<Harness start="zoo" />)
  await settle()
  const back = () => act(async () => { document.dispatchEvent(new Event('visibilitychange')) })
  search.mockRejectedValueOnce(new Error('down'))
  await back()
  expect(screen.getAllByRole('link')).toHaveLength(2)
  search.mockResolvedValueOnce(found([hit('b')]))
  await back()
  expect(screen.getByRole('link')).toHaveTextContent('Title b')
})

it('marks the words found in the title and the text, and what is written stays text (row 143)', async () => {
  search.mockResolvedValue(found([hit('a', { title: 'Zoo day', snippet: '…<img src=x onerror=alert(1)> at the zoo…' })]))
  render(<Harness />)
  type('zoo')
  await settle()
  const link = screen.getByRole('link')
  expect([...link.querySelectorAll('mark')].map((m) => m.textContent)).toEqual(['Zoo', 'zoo'])
  expect(link.querySelector('img')).toBeNull()
  expect(link).toHaveTextContent('…<img src=x onerror=alert(1)> at the zoo…')
  // The old results stay until the next answer: still marked with the words they were found by.
  search.mockReturnValue(new Promise(() => {}))
  type('zoo day')
  await settle()
  expect([...link.querySelectorAll('mark')].map((m) => m.textContent)).toEqual(['Zoo', 'zoo'])
})

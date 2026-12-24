import { act, fireEvent, render, screen } from '@testing-library/react'
import { api, type Memory, type OnThisDay } from '@/lib/api'
import { OnThisDayCard, useOnThisDay } from '../OnThisDayCard'

jest.mock('@/lib/api', () => ({ api: { onThisDay: { feed: jest.fn(), diary: jest.fn() } } }))
jest.mock('@/components/PhotoThumbnail', () => ({
  PhotoThumbnail: ({ photoId, alt }: { photoId: string; alt: string }) => <span data-testid="photo" data-alt={alt}>{photoId}</span>,
}))

const memory = (id: string, over: Partial<Memory> = {}): Memory => ({
  id, diary_id: 'd1', diary_name: 'Nora’s Diary', entry_date: '2025-12-22', entry_end_date: null,
  title: `Title ${id}`, photo_id: null, years_ago: 1, ...over,
})
const years = (...memories: Memory[]): OnThisDay => ({ kind: 'years', memories })
const rows = () => screen.getAllByRole('link').map((l) => l.textContent)

describe('the card', () => {
  it('lists each entry with how long ago, linking to it', () => {
    render(<OnThisDayCard found={years(memory('a'), memory('b', { years_ago: 3 }))} />)
    expect(screen.getByRole('region', { name: 'On this day' })).toBeInTheDocument()
    expect(rows()).toEqual(['Title a1 year ago', 'Title b3 years ago'])
    expect(screen.getAllByRole('link')[0]).toHaveAttribute('href', '/entries/a')
  })

  it('names the diary where several are mixed', () => {
    render(<OnThisDayCard found={years(memory('a'))} showDiary />)
    expect(rows()).toEqual(['Title a1 year ago · Nora’s Diary'])
  })

  it('a month ago says so once, in the heading, with the day in the row', () => {
    render(<OnThisDayCard found={{ kind: 'month', memories: [memory('a', { years_ago: 0, entry_date: '2026-11-22' })] }} />)
    expect(screen.getByRole('region', { name: 'A month ago today' })).toBeInTheDocument()
    expect(screen.getByRole('link')).toHaveTextContent(/^Title a.*November.*$/)
    expect(screen.queryByText(/years? ago/)).toBeNull()
  })

  it('shows the first photo, and an entry without a title or photo', () => {
    render(<OnThisDayCard found={years(memory('a', { photo_id: 'p1' }), memory('b', { title: ' ' }))} />)
    expect(screen.getAllByTestId('photo').map((p) => p.textContent)).toEqual(['p1'])
    expect(rows()[1]).toBe('(no title yet)1 year ago')
  })

  it('shows three, and the rest on request', () => {
    render(<OnThisDayCard found={years(...['a', 'b', 'c', 'd', 'e'].map((id) => memory(id)))} />)
    expect(rows()).toHaveLength(3)
    fireEvent.click(screen.getByRole('button', { name: 'Show 2 more' }))
    expect(rows()).toHaveLength(5)
    expect(screen.queryByRole('button')).toBeNull()
  })

  it.each([['nothing yet', null], ['nothing found', years()]])('%s: no card', (_, found) => {
    const { container } = render(<OnThisDayCard found={found} />)
    expect(container).toBeEmptyDOMElement()
  })
})

describe('useOnThisDay', () => {
  const feed = api.onThisDay.feed as jest.Mock
  const diary = api.onThisDay.diary as jest.Mock
  function Probe({ of }: { of: string | null }) {
    return <OnThisDayCard found={useOnThisDay(of)} />
  }

  beforeEach(() => {
    feed.mockReset().mockResolvedValue(years(memory('f')))
    diary.mockReset().mockImplementation((id: string) => Promise.resolve(years(memory(id))))
  })

  it('asks for nothing until it is told what', async () => {
    const { container, rerender } = render(<Probe of={null} />)
    await act(async () => {})
    expect(container).toBeEmptyDOMElement()
    expect(feed).not.toHaveBeenCalled()
    rerender(<Probe of="feed" />)
    expect(await screen.findByText('Title f')).toBeInTheDocument()
    expect(diary).not.toHaveBeenCalled()
  })

  it('never shows one diary’s entries on another', async () => {
    const { rerender } = render(<Probe of="d1" />)
    await screen.findByText('Title d1')
    let answer: (o: OnThisDay) => void = () => {}
    diary.mockReturnValue(new Promise((r) => { answer = r }))
    rerender(<Probe of="d2" />)
    expect(screen.queryByText('Title d1')).toBeNull()
    await act(async () => answer(years(memory('d2'))))
    expect(screen.getByText('Title d2')).toBeInTheDocument()
  })

  it('looks again when the person comes back, and a failure then changes nothing', async () => {
    render(<Probe of="feed" />)
    await screen.findByText('Title f')
    const back = () => act(async () => { document.dispatchEvent(new Event('visibilitychange')) })
    feed.mockRejectedValue(new Error('down'))
    await back()
    expect(screen.getByText('Title f')).toBeInTheDocument()
    feed.mockResolvedValue(years())
    await back()
    expect(screen.queryByText('Title f')).toBeNull()
  })

  it('a failure shows nothing', async () => {
    feed.mockRejectedValue(new Error('down'))
    const { container } = render(<Probe of="feed" />)
    await act(async () => {})
    expect(container).toBeEmptyDOMElement()
  })
})

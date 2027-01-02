import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { AddedToDraft } from '../AddedToDraft'
import { SelfShareLine } from '../SelfShareLine'
import { SharingSoon } from '../SharingSoon'
import { api, ApiError, type Entry, type RunningShare, type SelfShare } from '@/lib/api'
import { onSelfShareChange } from '@/lib/selfShare'

jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return { ...actual, api: { entries: { get: jest.fn(), keepAsDraft: jest.fn() }, selfShares: { list: jest.fn() } } }
})

const get = api.entries.get as jest.Mock
const keep = api.entries.keepAsDraft as jest.Mock
const list = api.selfShares.list as jest.Mock
const IN_A_DAY = new Date(Date.now() + 24 * 3600_000).toISOString()
const SOON: SelfShare = { state: 'scheduled', reason: null, shares_at: IN_A_DAY, people: 2 }
const KEPT: SelfShare = { state: 'waiting', reason: 'kept', shares_at: null, people: 2 }
const entry = (over: Partial<Entry> = {}) =>
  ({ id: 'e1', diary_id: 'd1', title: 'Zoo with Grandma', body_markdown: 'We saw the lions.', status: 'draft', can_edit: true, self_share: SOON, ...over }) as Entry
const running = (over: Partial<RunningShare> = {}): RunningShare => ({
  entry_id: 'e1', title: 'Zoo with Grandma', diary_id: 'd1', diary_name: 'Nora’s Diary', shares_at: IN_A_DAY, people: 2, ...over,
})

beforeEach(() => {
  jest.resetAllMocks()
  list.mockResolvedValue({ entries: [running()] })
  keep.mockResolvedValue(KEPT)
})

describe('the line on a draft', () => {
  it('says when and with how many, and can be stopped there', async () => {
    const onKept = jest.fn()
    const told = jest.fn()
    const off = onSelfShareChange(told)
    render(<SelfShareLine entry={entry()} onKept={onKept} onGone={jest.fn()} />)
    expect(screen.getByText(/^Shares itself with 2 people tomorrow at /)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Keep as draft' }))
    await waitFor(() => expect(onKept).toHaveBeenCalledWith(KEPT))
    expect(keep).toHaveBeenCalledWith('e1')
    expect(told).toHaveBeenCalledWith('e1') // the banner on the same page
    off()
  })

  it('says when it went out a moment before', async () => {
    keep.mockRejectedValue(new ApiError(409, 'already_shared', 'already_shared'))
    const onGone = jest.fn()
    render(<SelfShareLine entry={entry()} onKept={jest.fn()} onGone={onGone} />)
    fireEvent.click(screen.getByRole('button', { name: 'Keep as draft' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Too late: it was shared a moment ago.')
    expect(onGone).toHaveBeenCalled()
  })

  it('stays, and says so, when it could not be stopped', async () => {
    keep.mockRejectedValue(new Error('offline'))
    render(<SelfShareLine entry={entry()} onKept={jest.fn()} onGone={jest.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Keep as draft' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('It is still going to be shared. Try again.')
    expect(screen.getByRole('button', { name: 'Keep as draft' })).toBeEnabled()
  })

  it('offers Share now where there is no Publish button', () => {
    const share = jest.fn()
    render(<SelfShareLine entry={entry()} onKept={jest.fn()} onGone={jest.fn()} onShareNow={share} />)
    fireEvent.click(screen.getByRole('button', { name: 'Share now' }))
    expect(share).toHaveBeenCalled()
  })

  it('says what a waiting draft waits for, without buttons', () => {
    render(<SelfShareLine entry={entry({ self_share: { ...KEPT, reason: 'no_photo' } })} onKept={jest.fn()} onGone={jest.fn()} />)
    expect(screen.getByText('Add a photo and this shares itself 24 hours later.')).toBeInTheDocument()
    expect(screen.queryByRole('button')).toBeNull()
  })

  it.each([null, undefined, { ...SOON, state: 'off' } as SelfShare])('is not there for other drafts', (self_share) => {
    const { container } = render(<SelfShareLine entry={entry({ self_share })} onKept={jest.fn()} onGone={jest.fn()} />)
    expect(container).toBeEmptyDOMElement()
  })
})

describe('the banner', () => {
  it('names the entry, the diary, the time and the people, with a way to read and to stop it', async () => {
    render(<SharingSoon />)
    const banner = await screen.findByRole('region', { name: 'About to be shared' })
    expect(banner).toHaveTextContent(/'Zoo with Grandma' in Nora’s Diary will be shared with 2 people tomorrow at /)
    expect(screen.getByRole('link', { name: 'Read it' })).toHaveAttribute('href', '/entries/e1')
    list.mockResolvedValue({ entries: [] })
    fireEvent.click(screen.getByRole('button', { name: 'Keep as draft' }))
    await waitFor(() => expect(screen.queryByRole('region')).toBeNull())
    expect(keep).toHaveBeenCalledWith('e1')
  })

  it('on a diary shows only that diary, without its name', async () => {
    list.mockResolvedValue({ entries: [running({ entry_id: 'x', diary_id: 'd2', title: 'Other' }), running()] })
    render(<SharingSoon diaryId="d1" />)
    const banner = await screen.findByRole('region')
    expect(banner).toHaveTextContent(/'Zoo with Grandma' will be shared/)
    expect(banner).not.toHaveTextContent('Other')
  })

  it('shows three and opens the rest', async () => {
    list.mockResolvedValue({ entries: [1, 2, 3, 4, 5].map((n) => running({ entry_id: `e${n}`, title: `Day ${n}` })) })
    render(<SharingSoon />)
    expect(await screen.findAllByRole('listitem')).toHaveLength(3)
    fireEvent.click(screen.getByRole('button', { name: 'Show 2 more' }))
    expect(screen.getAllByRole('listitem')).toHaveLength(5)
  })

  it('names an entry without a title by its diary', async () => {
    list.mockResolvedValue({ entries: [running({ title: null })] })
    render(<SharingSoon />)
    expect(await screen.findByRole('region')).toHaveTextContent(/An entry in Nora’s Diary will be shared/)
  })

  it('is not there when nothing goes out, or when that is not known', async () => {
    list.mockResolvedValue({ entries: [] })
    const { container, unmount } = render(<SharingSoon />)
    await act(async () => {})
    expect(container).toBeEmptyDOMElement()
    unmount()
    list.mockRejectedValue(new Error('offline'))
    const again = render(<SharingSoon />)
    await act(async () => {})
    expect(again.container).toBeEmptyDOMElement()
  })

  it('looks again every minute, so a new one shows up on an open page', async () => {
    jest.useFakeTimers()
    try {
      list.mockResolvedValue({ entries: [] })
      render(<SharingSoon />)
      await act(async () => {})
      list.mockResolvedValue({ entries: [running()] })
      await act(async () => jest.advanceTimersByTime(60_000))
      expect(screen.getByRole('region')).toBeInTheDocument()
    } finally {
      jest.useRealTimers()
    }
  })
})

describe('after a photo was added somewhere else', () => {
  it('shows the story, the time and Keep as draft', async () => {
    get.mockResolvedValue(entry())
    render(<AddedToDraft entryId="e1" onDone={jest.fn()} />)
    const box = await screen.findByRole('region', { name: 'Zoo with Grandma' })
    expect(box).toHaveTextContent('We saw the lions.')
    expect(box).toHaveTextContent('Nobody checks that the story is true, so read it now.')
    expect(box).toHaveTextContent(/Shares itself with 2 people tomorrow at /)
    fireEvent.click(screen.getByRole('button', { name: 'Keep as draft' }))
    expect(await screen.findByText(/It stays a draft/)).toBeInTheDocument()
  })

  it('can be closed', async () => {
    get.mockResolvedValue(entry())
    const onDone = jest.fn()
    render(<AddedToDraft entryId="e1" onDone={onDone} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Close' }))
    expect(onDone).toHaveBeenCalled()
  })

  it.each([
    entry({ status: 'published', self_share: null }),
    entry({ self_share: { ...SOON, state: 'off' } }),
  ])('says nothing about an entry that does not share itself', async (other) => {
    get.mockResolvedValue(other)
    const { container } = render(<AddedToDraft entryId="e1" onDone={jest.fn()} />)
    await act(async () => {})
    expect(container).toBeEmptyDOMElement()
  })
})

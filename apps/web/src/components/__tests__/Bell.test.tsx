import { act, fireEvent, render, screen } from '@testing-library/react'
import { Bell } from '@/components/Bell'
import { api, type Notice } from '@/lib/api'
import { onShowComments, onShowDrafts, onShowEntry, onShowPhotoInbox } from '@/lib/talk'

jest.mock('@/lib/api', () => ({ api: { bell: { list: jest.fn(), seen: jest.fn() } } }))
let mockFeed: Record<string, unknown>
jest.mock('@/lib/feed-summary', () => ({ useFeedSummary: () => mockFeed }))
const mockRefresh = jest.fn()

const list = api.bell.list as jest.Mock
const seen = api.bell.seen as jest.Mock

const notice = (over: Partial<Notice> = {}): Notice => ({
  kind: 'comment', entry_id: 'e1', entry_title: 'Swings', diary_id: 'd1', diary_name: 'Nora’s Diary', drafts: 0,
  names: ['Ana'], reactions: [], at: new Date().toISOString(), is_new: true, ...over,
})
const summary = (new_notices?: number, pathname = '/diaries') => {
  mockFeed = { summary: { new_entries: 0, new_notices, home: '/diaries', own_diaries: [] }, pathname, refresh: mockRefresh }
}

beforeEach(() => {
  jest.clearAllMocks()
  summary(0)
  seen.mockResolvedValue(undefined)
  mockRefresh.mockResolvedValue(null)
})

const bell = () => screen.getByRole('button', { name: /^Notices/ })
const open = () => act(async () => fireEvent.click(bell()))

it.each([
  [0, 'Notices', ''],
  [undefined, 'Notices', ''], // an answer from before this release
  [2, 'Notices, 2 new', '2'],
  [12, 'Notices, 12 new', '9+'],
])('shows how many are new: %s', (n, name, badge) => {
  summary(n)
  render(<Bell />)
  expect(bell()).toHaveAccessibleName(name)
  expect(bell()).toHaveTextContent(badge)
})

it('opening it shows the list and clears the count for what it showed', async () => {
  summary(1)
  list.mockResolvedValue({ notices: [notice(), notice({ entry_id: 'e2', names: ['Leo'], is_new: false })], as_of: 'T1' })
  render(<Bell />)
  await open()
  const links = screen.getAllByRole('link')
  expect(links.map((l) => l.getAttribute('href'))).toEqual(['/entries/e1#comments', '/entries/e2#comments'])
  expect(links[0]).toHaveTextContent(/Ana commented on 'Swings'.*Nora’s Diary · just now/)
  expect(links[0]).toHaveTextContent('New')
  expect(links[1]).not.toHaveTextContent('New')
  expect(seen).toHaveBeenCalledWith('T1')
  expect(mockRefresh).toHaveBeenCalledTimes(1)
})

it('says so when there is nothing', async () => {
  list.mockResolvedValue({ notices: [], as_of: 'T1' })
  render(<Bell />)
  await open()
  expect(screen.getByText('Nothing new yet. Comments and reactions will show up here.')).toBeInTheDocument()
})

it('a list that does not load keeps the count, and can be tried again', async () => {
  summary(1)
  list.mockRejectedValueOnce(new Error('down'))
  render(<Bell />)
  await open()
  expect(screen.getByRole('alert')).toHaveTextContent('Notices could not be loaded.')
  expect(seen).not.toHaveBeenCalled()
  list.mockResolvedValueOnce({ notices: [notice()], as_of: 'T1' })
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Try again' })))
  expect(screen.getByRole('link')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).toBeNull()
})

it('a count that cannot be cleared does not get in the way', async () => {
  seen.mockRejectedValue(new Error('down'))
  list.mockResolvedValue({ notices: [notice()], as_of: 'T1' })
  render(<Bell />)
  await open()
  expect(screen.getByRole('link')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).toBeNull()
})

it('a notice for the entry already on screen asks for its comments again, without leaving the page', async () => {
  const shown = jest.fn()
  const stop = onShowComments('e1', shown)
  summary(1, '/entries/e1')
  list.mockResolvedValue({ notices: [notice({ comment_id: 'c1' }), notice({ entry_id: 'e2' })], as_of: 'T1' })
  render(<Bell />)
  await open()
  const [here] = screen.getAllByRole('link')
  expect(fireEvent.click(here)).toBe(false) // the link's own navigation is off
  expect(shown.mock.calls).toEqual([['c1']])
  expect(screen.queryByRole('region', { name: 'Notices' })).toBeNull()
  stop()
})

it('tapping a notice for another entry just follows the link, and closes the list', async () => {
  const shown = jest.fn()
  const stop = onShowComments('e2', shown)
  summary(1, '/entries/e1')
  list.mockResolvedValue({ notices: [notice({ entry_id: 'e2' })], as_of: 'T1' })
  render(<Bell />)
  await open()
  await act(async () => { fireEvent.click(screen.getByRole('link')) })
  expect(shown).not.toHaveBeenCalled()
  expect(screen.queryByRole('link')).toBeNull()
  stop()
})

it('a diary a friend shared is named once (row 147)', async () => {
  list.mockResolvedValue({
    notices: [notice({ kind: 'diary_shared', entry_id: null, entry_title: null, names: ['Sam'] })], as_of: 'T1',
  })
  render(<Bell />)
  await open()
  const line = screen.getByRole('link', { name: /Sam shared/ })
  expect(line.textContent!.match(/Nora’s Diary/g)).toHaveLength(1)
  expect(line).toHaveAttribute('href', '/diaries/d1')
})

describe('new drafts (row 128)', () => {
  const drafts = (over: Partial<Notice> = {}) =>
    notice({ kind: 'drafts', entry_id: null, entry_title: null, names: [], drafts: 3, ...over })

  it('one line for the diary, which it names once, leading to the page to review them', async () => {
    list.mockResolvedValue({ notices: [drafts(), drafts({ diary_id: 'd2', diary_name: 'Leo’s Diary', drafts: 1 })], as_of: 'T1' })
    render(<Bell />)
    await open()
    const [three, one] = screen.getAllByRole('link')
    expect(three).toHaveAttribute('href', '/diaries/d1/review')
    expect(three.textContent).toBe('3 new drafts to look at in Nora’s Diaryjust nowNew')
    expect(one).toHaveAttribute('href', '/diaries/d2/review')
    expect(one).toHaveTextContent('1 new draft to look at in Leo’s Diary')
  })

  it.each([
    ['/diaries/d1/review', 1], // already there: a link there would change nothing on screen
    ['/diaries/d1', 0],
    ['/diaries/d2/review', 0],
    ['/diaries', 0],
  ])('tapped on %s, asks the open page for its drafts %s times', async (pathname, times) => {
    const shown = jest.fn()
    const stop = onShowDrafts('d1', shown)
    summary(1, pathname)
    list.mockResolvedValue({ notices: [drafts()], as_of: 'T1' })
    render(<Bell />)
    await open()
    await act(async () => { fireEvent.click(screen.getByRole('link')) })
    expect(shown).toHaveBeenCalledTimes(times)
    expect(screen.queryByRole('region', { name: 'Notices' })).toBeNull()
    stop()
  })
})

it('closes with Escape, a tap outside, or moving focus out, and loads afresh each time', async () => {
  list.mockResolvedValue({ notices: [notice()], as_of: 'T1' })
  render(<><Bell /><button type="button">Account menu</button></>)
  const outside = screen.getByRole('button', { name: 'Account menu' })
  await open()
  expect(bell()).toHaveAttribute('aria-expanded', 'true')
  fireEvent.keyDown(document, { key: 'Escape' })
  expect(screen.queryByRole('link')).toBeNull()
  expect(bell()).toHaveFocus()
  await open()
  fireEvent.mouseDown(outside)
  expect(screen.queryByRole('link')).toBeNull()
  await open()
  act(() => outside.focus())
  expect(screen.queryByRole('link')).toBeNull()
  await open()
  await open() // a second tap on the bell closes it
  expect(bell()).toHaveAttribute('aria-expanded', 'false')
  expect(list).toHaveBeenCalledTimes(4)
})

describe('special days (row 140)', () => {
  const special = (name: string, over: Partial<Notice> = {}) =>
    notice({
      kind: 'special_day', entry_id: null, entry_title: null, names: [],
      special_day: { name, childs: false, date: '2027-12-24', is_today: true }, ...over,
    })

  it('a line per day: it opens the diary, or your diaries when several have no entry', async () => {
    const at = new Date().toISOString() // two days on one date begin at the same moment
    const error = jest.spyOn(console, 'error').mockImplementation(() => {})
    list.mockResolvedValue({
      notices: [special('Christmas Eve', { at }), special('First night of Hanukkah', { at }), special('Holi', { diary_id: null, diary_name: null })],
      as_of: 'T1',
    })
    render(<Bell />)
    await open()
    const links = screen.getAllByRole('link')
    expect(links.map((l) => l.getAttribute('href'))).toEqual(['/diaries/d1', '/diaries/d1', '/diaries'])
    expect(links[0].textContent).toBe('It’s Christmas Eve. Add an entry?Nora’s Diary · just nowNew')
    expect(links[2].textContent).toBe('It’s Holi. Add an entry?just nowNew')
    expect(error).not.toHaveBeenCalled() // no two lines share a key
    error.mockRestore()
  })

  it('twins with a diary each have a line each, and each names its diary', async () => {
    const at = new Date().toISOString()
    const error = jest.spyOn(console, 'error').mockImplementation(() => {})
    const birthday = { special_day: { name: 'Birthday', childs: true, date: '2027-03-14', is_today: true }, at }
    list.mockResolvedValue({
      notices: [special('', birthday), special('', { ...birthday, diary_id: 'd2', diary_name: 'Leo’s Diary' })],
      as_of: 'T1',
    })
    render(<Bell />)
    await open()
    expect(screen.getAllByRole('link').map((l) => l.textContent)).toEqual([
      'Birthday today. Add an entry?Nora’s Diary · just nowNew',
      'Birthday today. Add an entry?Leo’s Diary · just nowNew',
    ])
    expect(error).not.toHaveBeenCalled() // no two lines share a key
    error.mockRestore()
  })

  it('tapped on that diary it asks for no drafts', async () => {
    const shown = jest.fn()
    const stop = onShowDrafts('d1', shown)
    summary(1, '/diaries/d1')
    list.mockResolvedValue({ notices: [special('Christmas Eve')], as_of: 'T1' })
    render(<Bell />)
    await open()
    await act(async () => { fireEvent.click(screen.getByRole('link')) })
    expect(shown).not.toHaveBeenCalled()
    expect(screen.queryByRole('link')).toBeNull()
    stop()
  })
})

it('a tag leads to the entry, also when it is on screen already (row 148)', async () => {
  summary(1, '/entries/e1')
  const shown = jest.fn()
  const refreshed = jest.fn()
  const stops = [onShowComments('e1', shown), onShowEntry('e1', refreshed)]
  list.mockResolvedValue({ notices: [notice({ kind: 'tagged', names: ['Sam'], diary_id: null, diary_name: null })], as_of: 'T1' })
  render(<Bell />)
  await open()
  const link = screen.getByRole('link')
  expect(link).toHaveTextContent("Sam tagged you in 'Swings'just now")
  expect(link).toHaveAttribute('href', '/entries/e1')
  fireEvent.click(link)
  expect(shown).not.toHaveBeenCalled()
  expect(refreshed).toHaveBeenCalledTimes(1) // the open page shows the tag now
  stops.forEach((stop) => stop())
})

it('two friends tagged in one save are two lines', async () => {
  const errors = jest.spyOn(console, 'error').mockImplementation(() => {})
  const at = new Date().toISOString()
  const line = (who: string) => notice({ kind: 'tagged_friend', names: ['Uma', who], at })
  list.mockResolvedValue({ notices: [line('Kate'), line('Leo')], as_of: 'T1' })
  render(<Bell />)
  await open()
  expect(screen.getAllByRole('link')).toHaveLength(2)
  expect(errors).not.toHaveBeenCalled() // React's warning about two lines with one key
  errors.mockRestore()
})

it.each([
  [{ kind: 'photos', names: ['Sam'], photos: 1 }, 'Sam sent you a photo', '/photo-inbox'],
  [{ kind: 'photos', names: ['Sam'], photos: 5 }, 'Sam sent you 5 photos', '/photo-inbox'],
  [{ kind: 'photos_sent', names: ['Uma', 'Kate'], photos: 2, entry_id: 'e1', entry_title: 'Beach day' }, "Uma sent Kate 2 photos from 'Beach day'", '/entries/e1'],
  [{ kind: 'photos_sent', names: ['Uma', 'Kate'], photos: 2, diary_id: 'd1' }, 'Uma sent Kate 2 photos from an entry that was deleted', '/diaries/d1'],
  [{ kind: 'photos_deleted', at: '2026-12-30T18:00:00Z', names: ['Uma'], can_come_back: true, photos: 3, entries: 1, entry_id: 'e1', entry_title: 'Zoo', diary_id: 'd1', diary_name: 'Max' }, "Uma deleted 3 photos that were on 'Zoo'. Only Uma can restore them, until January 28.", '/entries/e1'],
  [{ kind: 'photos_deleted', at: '2026-12-30T18:00:00Z', names: ['Uma'], can_come_back: true, photos: 1, entries: 1, entry_id: 'e1', diary_id: 'd1', diary_name: 'Max' }, 'Uma deleted a photo that was on an entry in Max. Only Uma can restore it, until January 28.', '/entries/e1'],
  [{ kind: 'photos_deleted', at: '2026-12-30T18:00:00Z', names: ['Uma'], can_come_back: true, photos: 1, entries: 2, diary_id: 'd1', diary_name: 'Max' }, 'Uma deleted a photo that was on 2 entries in Max. Only Uma can restore it, until January 28.', '/diaries/d1'],
  [{ kind: 'wish_list', names: ['Sam'], page_title: 'Nora turns 6', page_path: '/p/tok' }, "Sam sent you a wish list: 'Nora turns 6'", '/p/tok'],
  [{ kind: 'party', names: ['Sam'], page_title: 'Nora turns 6', page_path: '/p/tok' }, "Sam sent you an invitation: 'Nora turns 6'", '/p/tok'],
])('what a friend sent you by name (row 147): %j', async (over, text, href) => {
  list.mockResolvedValue({
    notices: [notice({ entry_id: null, entry_title: null, diary_id: null, diary_name: null, ...over } as Partial<Notice>)], as_of: 'T1',
  })
  render(<Bell />)
  await open()
  const link = screen.getByRole('link', { name: new RegExp(text.replace(/[()?]/g, '.')) })
  expect(link).toHaveAttribute('href', href)
})

it('promises no restoring when it wouldn’t bring the photos back to the entry (row 156)', async () => {
  const gone = notice({ kind: 'photos_deleted', names: ['Uma'], can_come_back: false, photos: 3, entries: 1, entry_title: 'Zoo' })
  list.mockResolvedValue({ notices: [gone], as_of: 'T1' })
  render(<Bell />)
  await open()
  expect(screen.getByRole('link')).toHaveTextContent("Uma deleted 3 photos that were on 'Zoo'")
  expect(screen.getByRole('link')).not.toHaveTextContent('restore')
})

it('photos sent to you while the photo inbox is on screen: it looks again', async () => {
  const shown = jest.fn()
  const stop = onShowPhotoInbox(shown)
  summary(1, '/photo-inbox')
  list.mockResolvedValue({ notices: [notice({ kind: 'photos', entry_id: null, photos: 2 })], as_of: 'T1' })
  render(<Bell />)
  await open()
  await act(async () => { fireEvent.click(screen.getByRole('link')) })
  expect(shown).toHaveBeenCalledTimes(1)
  stop()
})

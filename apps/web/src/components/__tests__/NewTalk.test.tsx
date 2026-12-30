/** Row 155: which entries of your diary have comments or reactions you haven't seen. */
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { NewTalkBox, useNewTalk } from '@/components/NewTalk'
import { api, type NewTalkEntry } from '@/lib/api'

jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: { talk: { newIn: jest.fn(), allSeen: jest.fn() } },
}))
const newIn = api.talk.newIn as jest.Mock
const allSeen = api.talk.allSeen as jest.Mock

const entry = (id: string, over: Partial<NewTalkEntry> = {}): NewTalkEntry => ({
  entry_id: id, title: `Entry ${id}`, entry_date: '2026-12-14', entry_end_date: null, comments: 1, reactions: 0, ...over,
})
const answer = (...entries: NewTalkEntry[]) => newIn.mockResolvedValue({ as_of: '2026-12-29T10:00:00Z', entries })

function Page({ of }: { of: string | null }) {
  const news = useNewTalk(of)
  return <><NewTalkBox news={news} /><output>{Object.keys(news.byEntry).join(' ')}</output></>
}
const show = async (of: string | null = 'd1') => {
  await act(async () => { render(<Page of={of} />) })
}
const box = () => screen.queryByRole('region', { name: 'New since you last looked' })
const lines = () => within(box()!).getAllByRole('link').map((a) => a.textContent)

beforeEach(() => jest.resetAllMocks())

it('names each entry, says what is new, and opens it at its comments', async () => {
  answer(entry('a', { title: 'Day at the zoo', comments: 2 }), entry('b', { title: null, comments: 1, reactions: 1 }), entry('c', { comments: 0, reactions: 3 }))
  await show()
  expect(newIn).toHaveBeenCalledWith('d1')
  const [zoo, untitled, liked] = within(box()!).getAllByRole('link')
  expect(zoo).toHaveAttribute('href', '/entries/a#comments')
  expect(zoo).toHaveTextContent('Day at the zoo')
  expect(zoo).toHaveTextContent('2 new comments')
  expect(untitled).toHaveTextContent('(no title yet)')
  expect(untitled).toHaveTextContent(/1 new comment.*1 new reaction/)
  expect(liked).toHaveTextContent('3 new reactions')
  expect(liked).not.toHaveTextContent('comment')
  expect(screen.getByRole('status')).toHaveTextContent('a b c')
})

it('shows three, and the others on a tap', async () => {
  answer(...['a', 'b', 'c', 'd', 'e'].map((id) => entry(id)))
  await show()
  expect(lines()).toHaveLength(3)
  fireEvent.click(screen.getByRole('button', { name: 'Show 2 more' }))
  expect(lines()).toHaveLength(5)
})

it('is not there without news, for somebody else’s diary, or when asking failed', async () => {
  answer()
  await show()
  expect(box()).toBeNull()
  newIn.mockClear()
  await show(null)
  expect(newIn).not.toHaveBeenCalled()
  newIn.mockRejectedValue(new Error('down'))
  await show('d2')
  expect(box()).toBeNull()
})

it('"Mark all as seen" sends the time of the list, then asks again: something may have come since', async () => {
  answer(entry('a'), entry('b'))
  await show()
  allSeen.mockResolvedValue(undefined)
  answer(entry('b'))
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Mark all as seen' })))
  expect(allSeen).toHaveBeenCalledWith('d1', '2026-12-29T10:00:00Z')
  expect(lines()).toHaveLength(1)
})

it('clears even when asking again fails', async () => {
  answer(entry('a'))
  await show()
  allSeen.mockResolvedValue(undefined)
  newIn.mockRejectedValue(new Error('down'))
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Mark all as seen' })))
  expect(box()).toBeNull()
})

it('says so when they could not be marked, and keeps them', async () => {
  answer(entry('a'))
  await show()
  allSeen.mockRejectedValue(new Error('down'))
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Mark all as seen' })))
  expect(screen.getByRole('alert')).toHaveTextContent('Not marked as seen. Try again.')
  expect(lines()).toHaveLength(1)
})

it('looks again when you come back to the tab', async () => {
  answer(entry('a'), entry('b'))
  await show()
  answer(entry('b'))
  await act(async () => { document.dispatchEvent(new Event('visibilitychange')) })
  expect(lines()).toHaveLength(1)
})

const comeBack = () => act(async () => { document.dispatchEvent(new Event('visibilitychange')) })

it('shows them when you come back after the first try failed', async () => {
  newIn.mockRejectedValue(new Error('down'))
  await show()
  answer(entry('a'))
  await comeBack()
  expect(lines()).toHaveLength(1)
})

it('an older, slower answer does not bring back what was just marked as seen', async () => {
  answer(entry('a'))
  await show()
  let late: (found: unknown) => void = () => {}
  newIn.mockReturnValue(new Promise((resolve) => { late = resolve }))
  await comeBack()
  allSeen.mockResolvedValue(undefined)
  answer()
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Mark all as seen' })))
  expect(box()).toBeNull()
  await act(async () => late({ as_of: '2026-12-29T10:00:00Z', entries: [entry('a')] }))
  expect(box()).toBeNull()
})

it('one asked for before the save, and answered during it, does not either', async () => {
  answer(entry('a'))
  await show()
  let saved: () => void = () => {}
  allSeen.mockReturnValue(new Promise<void>((resolve) => { saved = resolve }))
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Mark all as seen' })))
  let late: (found: unknown) => void = () => {}
  newIn.mockReturnValueOnce(new Promise((resolve) => { late = resolve }))
  await comeBack()
  newIn.mockRejectedValue(new Error('down'))
  await act(async () => saved())
  await act(async () => late({ as_of: '2026-12-29T10:00:00Z', entries: [entry('a')] }))
  expect(box()).toBeNull()
})

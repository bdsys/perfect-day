import { fireEvent, render, screen } from '@testing-library/react'
import type { FeedEntry } from '@/lib/api'
import { FeedCard } from '@/components/FeedCard'

jest.mock('@/components/FeedPhotos', () => ({
  FeedPhotos: ({ photoIds, day }: { photoIds: string[]; day: string }) => <p>{`photos ${photoIds.join()} of ${day}`}</p>,
}))
jest.mock('@/components/EntryTalk', () => ({
  EntryTalk: ({ entryId, start }: { entryId: string; start: unknown }) => <p>{`talk ${entryId} ${JSON.stringify(start)}`}</p>,
}))

const entry: FeedEntry = {
  id: 'e1',
  diary_id: 'd1',
  diary_name: 'Nora’s Diary',
  owner: { id: 'p1', name: 'Sam', avatar: { kind: 'initial' } },
  entry_date: '2026-12-12',
  entry_end_date: null,
  title: 'Swings',
  body_markdown: 'A morning at the park.',
  photo_ids: ['a', 'b'],
  published_at: '2026-12-13T10:00:00Z',
  just_us: false,
  reactions: [],
  comment_count: 0,
}
const card = (over: Partial<FeedEntry> = {}, isNew = false) =>
  render(<FeedCard entry={{ ...entry, ...over }} isNew={isNew} />)

it('shows whose day it was, the photos and the story', () => {
  card()
  expect(screen.getByRole('link', { name: 'Nora’s Diary' })).toHaveAttribute('href', '/diaries/d1')
  expect(screen.getByText(/^Sam · .*12/)).toBeInTheDocument()
  expect(screen.getByText('photos a,b of 2026-12-12')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Swings' })).toHaveAttribute('href', '/entries/e1')
  expect(screen.getByText('A morning at the park.')).toBeInTheDocument()
  expect(screen.queryByText('New')).toBeNull()
})

it('can be reacted to and commented on (row 122)', () => {
  card({ reactions: [{ kind: 'love', name: 'Ana', mine: false }], comment_count: 2 })
  expect(
    screen.getByText('talk e1 {"reactions":[{"kind":"love","name":"Ana","mine":false}],"comments":2}'),
  ).toBeInTheDocument()
})

it('says how many are tagged, and marks their names in the story', () => {
  card({ tagged_names: ['Kate', 'Leo'], body_markdown: 'Kate dug.' })
  expect(screen.getByText(/^Sam · .* · 2 tagged$/)).toBeInTheDocument()
  expect(screen.getByText('Kate')).toHaveClass('tagged-name')
})

it('doesn’t count to one for somebody told they are tagged', () => {
  card({ tagged: true, tagged_names: ['Kate'] })
  expect(screen.getByText(/^You’re tagged · /)).toBeInTheDocument()
  expect(screen.queryByText(/1 tagged/)).toBeNull()
})

it('says nothing about tags when nobody is', () => {
  card({ tagged_names: [] })
  expect(screen.queryByText(/tagged/)).toBeNull()
})

it('says New when it is', () => {
  card({}, true)
  expect(screen.getByText('New')).toBeInTheDocument()
})

it('says how many photos were added since it was seen', () => {
  const { rerender } = render(<FeedCard entry={entry} isNew newPhotos={4} />)
  expect(screen.getByText('4 new photos')).toBeInTheDocument()
  expect(screen.queryByText('New')).toBeNull()
  rerender(<FeedCard entry={entry} isNew newPhotos={1} />)
  expect(screen.getByText('1 new photo')).toBeInTheDocument()
})

it('an entry with no title, story or photos still shows', () => {
  card({ title: null, body_markdown: null, photo_ids: [] })
  expect(screen.getByRole('link', { name: '(no title yet)' })).toBeInTheDocument()
  expect(screen.queryByText(/^photos/)).toBeNull()
  expect(screen.queryByRole('button')).toBeNull()
})

const words = (n: number) => 'word '.repeat(Math.ceil(n / 5)).slice(0, n - 3) + 'end'

it('a story of 320 characters is shown whole', () => {
  card({ body_markdown: words(320) })
  expect(screen.queryByRole('button', { name: 'Read more' })).toBeNull()
  expect(screen.getByText(/end$/)).toBeInTheDocument()
})

it('a longer one stops, and Read more opens the rest', () => {
  card({ body_markdown: words(321) })
  expect(screen.queryByText(/end$/)).toBeNull()
  expect(screen.getByText(/word…$/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Read more' }))
  expect(screen.getByText(/end$/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Read more' })).toBeNull()
  // The button is gone, so the keyboard goes on from the story, not from the top of the page.
  expect(screen.getByText(/end$/)).toHaveFocus()
})

it('many short lines stop after six', () => {
  card({ body_markdown: 'l1\nl2\nl3\nl4\nl5\nl6\nl7' })
  expect(screen.getByText(/l6…$/)).toBeInTheDocument()
  expect(screen.queryByText(/l7/)).toBeNull()
})

it('shows how old the child was, when the diary has a birth date', () => {
  card({ child_age: '3 years, 2 months' })
  expect(screen.getByText(/^Sam · .*12.* · 3 years, 2 months$/)).toBeInTheDocument()
})

it('shows nothing after the date without one', () => {
  card({ child_age: null })
  expect(screen.getByText(/^Sam · .*2026$/)).toBeInTheDocument()
})

it('marks an entry that only the owner and editors see', () => {
  const { unmount } = card()
  expect(screen.queryByText('Just for us')).toBeNull()
  unmount()
  card({ just_us: true })
  expect(screen.getByText('Just for us')).toHaveClass('status-badge')
})

it('an entry you are tagged in names its owner and no diary (row 148)', () => {
  card({ tagged: true, diary_id: null, diary_name: null })
  expect(screen.getByText('Sam')).toBeInTheDocument()
  expect(screen.getByText(/^You’re tagged · .*12/)).toBeInTheDocument()
  expect(screen.getAllByRole('link').map((l) => l.getAttribute('href'))).toEqual(['/entries/e1'])
})

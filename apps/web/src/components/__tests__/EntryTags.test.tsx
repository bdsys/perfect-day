import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { EntryTags } from '@/components/EntryTags'
import { api, ApiError, type Person } from '@/lib/api'
import { showTags } from '@/lib/talk'

jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: { entries: { taggable: jest.fn(), tag: jest.fn(), untag: jest.fn() } },
}))

const entries = api.entries as jest.Mocked<typeof api.entries>
const person = (name: string): Person => ({ id: `p-${name}`, name, avatar: { kind: 'initial' } })
const [kate, sam, mary] = ['Kate', 'Sam', 'Mary'].map(person)
const onChange = jest.fn()

const show = (over: Partial<Parameters<typeof EntryTags>[0]> = {}) =>
  render(<EntryTags entryId="e1" tags={[]} status="published" canEdit readOnly={false} userId="me" onChange={onChange} {...over} />)
const button = (name: string) => screen.getByRole('button', { name })
const click = async (el: HTMLElement) => act(async () => { fireEvent.click(el) })
const refused = (code: string, status = 409) => new ApiError(status, code, code)

beforeEach(() => {
  jest.resetAllMocks()
  entries.taggable.mockResolvedValue([sam, kate])
})

it('says who is there, to someone who only reads it', () => {
  show({ canEdit: false, tags: [kate, sam, mary] })
  expect(screen.getByText('With Kate, Sam and Mary')).toBeInTheDocument()
  expect(screen.queryByRole('button')).toBeNull()
})

it('is nothing at all to a reader when nobody is tagged', () => {
  const { container } = show({ canEdit: false })
  expect(container).toBeEmptyDOMElement()
})

it('tags with one tap and takes off with another', async () => {
  entries.tag.mockResolvedValue([kate, sam])
  entries.untag.mockResolvedValue()
  show({ tags: [kate] })
  await click(button('Tag someone'))
  expect(button('Tag someone')).toHaveAttribute('aria-expanded', 'true')
  const picks = within(screen.getByRole('group', { name: 'Tag someone' }))
  expect(picks.getByRole('button', { name: 'Kate' })).toHaveAttribute('aria-pressed', 'true')
  expect(picks.getByText(/They see this entry, its photos and all its comments, and nothing else in the diary/)).toBeInTheDocument()

  await click(picks.getByRole('button', { name: 'Sam' }))
  expect(entries.tag).toHaveBeenCalledWith('e1', sam.id)
  expect(onChange).toHaveBeenLastCalledWith([kate, sam])

  await click(picks.getByRole('button', { name: 'Kate' }))
  expect(entries.untag).toHaveBeenCalledWith('e1', kate.id)
  expect(onChange).toHaveBeenLastCalledWith([])
})

it('lets an editor take off somebody who is no friend of theirs', async () => {
  show({ tags: [mary] })
  await click(button('Tag someone'))
  expect(button('Mary')).toHaveAttribute('aria-pressed', 'true')
})

it.each([
  ['draft', /They can’t see it until you publish it for everyone/],
  ['just_us', /They can’t see it while it is just for us/],
] as const)('says that a tag opens nothing yet: %s', async (status, line) => {
  show({ status })
  await click(button('Tag someone'))
  expect(screen.getByText(line)).toBeInTheDocument()
})

it('leads to the friends page when there is nobody to pick', async () => {
  entries.taggable.mockResolvedValue([])
  show()
  await click(button('Tag someone'))
  expect(screen.getByRole('link', { name: 'Friends and family' })).toHaveAttribute('href', '/profile/friends')
})

it.each([
  [refused('too_many_tags'), 'An entry can have up to 10 people tagged.'],
  [refused('not_a_friend', 404), 'You aren’t friends with them any more.'],
  [refused('not_found', 404), 'That was not saved. Try again.'], // the entry is gone, not the friend
  [refused('display_name_required'), 'Fill in your name in your profile first, so they know who tagged them.'],
  [new Error('offline'), 'That was not saved. Try again.'],
])('says why a tag was refused', async (error, line) => {
  entries.tag.mockRejectedValue(error)
  show()
  await click(button('Tag someone'))
  await click(button('Sam'))
  expect(screen.getByRole('alert')).toHaveTextContent(line)
  expect(onChange).not.toHaveBeenCalled()
})

it('counts a tag that is gone already as taken off', async () => {
  entries.untag.mockRejectedValue(refused('not_found', 404))
  show({ tags: [kate] })
  await click(button('Tag someone'))
  await click(button('Kate'))
  expect(onChange).toHaveBeenCalledWith([])
})

it('can still take a tag off when the diary is read-only, and add none', async () => {
  show({ readOnly: true, tags: [kate] })
  await click(button('Tag someone'))
  expect(button('Kate')).toBeEnabled()
  expect(button('Sam')).toBeDisabled()
})

it('tries again when the friends did not load', async () => {
  entries.taggable.mockRejectedValueOnce(new Error('offline'))
  show()
  await click(button('Tag someone'))
  await click(button('Try again'))
  expect(button('Sam')).toBeInTheDocument()
})

it('lets the tagged person take their own tag off, after asking', async () => {
  const confirmed = jest.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
  entries.untag.mockResolvedValue()
  show({ canEdit: false, userId: kate.id, tags: [kate, sam], outside: true })
  await click(button('Remove my tag'))
  expect(entries.untag).not.toHaveBeenCalled()
  expect(confirmed).toHaveBeenCalledWith('Remove your tag? You won’t be able to open this entry any more.')
  await click(button('Remove my tag'))
  expect(entries.untag).toHaveBeenCalledWith('e1', kate.id)
  expect(onChange).toHaveBeenCalledWith([sam])
})

it('opens when it is led to, from this page or from the Feed', async () => {
  Element.prototype.scrollIntoView = jest.fn()
  const { unmount } = show({ tags: [kate] })
  await act(async () => {})
  expect(button('Tag someone')).toHaveAttribute('aria-expanded', 'false')
  await act(async () => showTags('e1'))
  expect(button('Tag someone')).toHaveAttribute('aria-expanded', 'true')
  expect(button('Tag someone')).toHaveFocus()
  expect(button('Kate')).toHaveAttribute('aria-pressed', 'true')
  unmount()
  window.location.hash = '#tags'
  show({ tags: [kate] })
  await act(async () => {})
  expect(button('Tag someone')).toHaveAttribute('aria-expanded', 'true')
  window.location.hash = ''
})

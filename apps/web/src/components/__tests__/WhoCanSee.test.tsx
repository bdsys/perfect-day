/** Row 152: who can see an entry, for those who can edit it. */
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { WhoCanSee } from '@/components/WhoCanSee'
import { api, ApiError, type Person, type WhoCanSeeList } from '@/lib/api'
import { CONFIRM_EVERYONE, CONFIRM_PRIVATE } from '@/lib/entryAudience'
import { onShowEntry, showEntry, showTags } from '@/lib/talk'

jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: { entries: { whoCanSee: jest.fn(), untag: jest.fn() }, photoShares: { turnOff: jest.fn() } },
}))

const entries = api.entries as jest.Mocked<typeof api.entries>
const photoShares = api.photoShares as jest.Mocked<typeof api.photoShares>
const person = (name: string): Person => ({ id: `p-${name}`, name, avatar: { kind: 'initial' } })
const [sam, kate, leo, mary, uma] = ['Sam', 'Kate', 'Leo', 'Mary', 'Uma'].map(person)
const list = (over: Partial<WhoCanSeeList> = {}): WhoCanSeeList => ({
  status: 'published', owner: sam, people: 4, others: 2, invited: 0, sent: [],
  members: [{ person: mary, can_edit: false }, { person: uma, can_edit: true }],
  outside: [{ person: kate, tagged_by: 'Sam', by_you: true, can_see_now: true }],
  ...over,
})
const alone = list({ people: 1, others: 0, members: [], outside: [] })
/** What an editor is told. */
const edits = (over: Partial<WhoCanSeeList> = {}) => list({ members: null, ...over })

const onTags = jest.fn()
const onAudience = jest.fn()
type Props = Parameters<typeof WhoCanSee>[0]
const element = (over: Partial<Props> = {}) => (
  <WhoCanSee entryId="e1" diaryId="d1" status="published" tags={[kate]} sends={0} disabled={false} onTags={onTags} onAudience={onAudience} {...over} />
)
async function show(answer: WhoCanSeeList, over: Partial<Props> = {}) {
  entries.whoCanSee.mockResolvedValue(answer)
  const page = render(element({ status: answer.status, ...over }))
  await act(async () => {})
  return page
}
const line = () => screen.getByRole('button', { name: /^Who can see this/ })
const button = (name: string | RegExp) => screen.getByRole('button', { name })
const click = async (el: HTMLElement) => act(async () => { fireEvent.click(el) })
const panel = () => screen.getByRole('group', { name: 'Who can see this' })
const part = (name: string) => within(within(panel()).getByRole('region', { name }))
let confirmed: jest.SpyInstance

beforeEach(() => {
  jest.resetAllMocks()
  confirmed = jest.spyOn(window, 'confirm').mockReturnValue(true)
  Element.prototype.scrollIntoView = jest.fn()
})

it.each([
  ['Who can see this: 4 people, 1 from outside the diary', list()],
  ['Who can see this: 3 people', list({ people: 3, outside: [] })],
  ['Who can see this: only you', alone],
  ['Who can see this: you and the people who can edit this diary', list({ status: 'draft', people: null })],
  ['Who can see this: you and the people who can edit this diary', edits({ status: 'just_us', people: null })],
  ['Who can see this: only you', list({ status: 'draft', people: null, members: [{ person: mary, can_edit: false }] })],
] as const)('the line says "%s"', async (words, answer) => {
  await show(answer)
  expect(line()).toHaveTextContent(words)
  expect(line()).toHaveAttribute('aria-expanded', 'false')
})

it('names everybody to the owner, and leads to where sharing is managed', async () => {
  await show(list({ invited: 2 }))
  await click(line())
  const inside = part('In the diary')
  expect(inside.getAllByRole('listitem').map((li) => li.textContent)).toEqual(['You', 'Mary', 'Uma · can edit'])
  expect(inside.getByText('2 more are invited, and will see it once they join.')).toBeInTheDocument()
  expect(inside.getByRole('link', { name: 'Manage sharing' })).toHaveAttribute('href', '/diaries/d1/sharing')
  await click(line())
  expect(screen.queryByRole('group')).toBeNull()
})

it('gives an editor the owner and a number', async () => {
  await show(edits())
  await click(line())
  const inside = part('In the diary')
  expect(inside.getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Sam, whose diary it is', 'You', '2 others'])
  expect(inside.queryByRole('link')).toBeNull()
})

it('says who from outside sees only this entry, and who tagged them', async () => {
  await show(list({
    people: 6,
    outside: [
      { person: kate, tagged_by: 'Sam', by_you: true, can_see_now: true },
      { person: leo, tagged_by: 'Uma', by_you: false, can_see_now: true },
      { person: mary, tagged_by: null, by_you: false, can_see_now: true },
    ],
  }))
  await click(line())
  const outside = part('From outside the diary: this entry only')
  expect(outside.getAllByRole('listitem').map((li) => li.textContent)).toEqual([
    'Kate · tagged by youRemove', 'Leo · tagged by UmaRemove', 'Mary · taggedRemove',
  ])
})

it('says so when nobody is from outside', async () => {
  await show(alone)
  await click(line())
  expect(part('From outside the diary: this entry only').getByText('Nobody.')).toBeInTheDocument()
})

it('Remove asks, takes the tag off and tells the page', async () => {
  await show(list())
  await click(line())
  confirmed.mockReturnValueOnce(false)
  await click(button('Remove Kate'))
  expect(confirmed).toHaveBeenCalledWith('Kate will no longer be able to open this entry. Anything they saved stays with them.')
  expect(entries.untag).not.toHaveBeenCalled()

  entries.whoCanSee.mockResolvedValue(list({ people: 3, outside: [] }))
  await click(button('Remove Kate'))
  expect(entries.untag).toHaveBeenCalledWith('e1', kate.id)
  expect(onTags).toHaveBeenCalledWith([])
  expect(line()).toHaveTextContent('Who can see this: 3 people')
})

it('somebody gone already counts as removed; any other failure says so', async () => {
  await show(list())
  await click(line())
  entries.untag.mockRejectedValueOnce(new Error('offline'))
  await click(button('Remove Kate'))
  expect(screen.getByRole('alert')).toHaveTextContent('That was not changed. Try again.')
  expect(onTags).not.toHaveBeenCalled()
  entries.untag.mockRejectedValueOnce(new ApiError(404, 'not_tagged', 'not_tagged'))
  await click(button('Remove Kate'))
  expect(onTags).toHaveBeenCalledWith([])
  expect(screen.queryByRole('alert')).toBeNull()
})

it('lists photos that were sent, and turns off a link nobody opened', async () => {
  const listening = jest.fn()
  const stop = onShowEntry('e1', listening)
  await show(list({
    sent: [
      { name: 'Eve', photos: 3, share_id: null },
      { name: null, photos: 1, share_id: null },
      { name: null, photos: 2, share_id: 's1' },
    ],
  }))
  await click(line())
  const sent = part('Were sent photos from this entry')
  expect(sent.getAllByRole('listitem').map((li) => li.textContent)).toEqual([
    'Eve · 3 photos', 'Somebody · 1 photo', 'A link nobody has opened yet · 2 photosTurn off',
  ])
  expect(sent.getByText('They have their own copies, which can’t be taken back.')).toBeInTheDocument()
  await click(button('Turn off'))
  expect(photoShares.turnOff).toHaveBeenCalledWith('s1')
  expect(entries.whoCanSee).toHaveBeenCalledTimes(3) // at first, on opening, and now
  expect(listening).toHaveBeenCalled() // the "Send photos" list beside the photos
  stop()
})

it('has nothing about sent photos when there are none', async () => {
  await show(list())
  await click(line())
  expect(within(panel()).queryByRole('region', { name: 'Were sent photos from this entry' })).toBeNull()
})

it.each([
  ['draft', 'Only you and the people who can edit this diary can see it now. The others will once it is published for everyone.'],
  ['just_us', 'Only you and the people who can edit this diary can see it now.'],
] as const)('a %s says who can’t see it now', async (status, words) => {
  await show(list({ status, people: null, invited: 1, outside: [{ person: kate, tagged_by: 'Sam', by_you: true, can_see_now: false }] }))
  await click(line())
  expect(part('In the diary').getByText('1 more is invited.')).toBeInTheDocument() // a reader wouldn't see it
  expect(within(panel()).getByText(words)).toBeInTheDocument()
  expect(part('In the diary').getAllByRole('listitem').map((li) => li.textContent)).toEqual([
    'You', 'Mary · can’t see it now', 'Uma · can edit',
  ])
  expect(part('From outside the diary: this entry only').getByRole('listitem')).toHaveTextContent('Kate · tagged by you · can’t see it now')
})

it.each([
  ['published', 'Make it just for us', CONFIRM_PRIVATE, 'us'],
  ['just_us', 'Share with everyone', CONFIRM_EVERYONE, 'everyone'],
] as const)('%s: "%s" asks first', async (status, label, question, audience) => {
  await show(list({ status }))
  await click(line())
  confirmed.mockReturnValueOnce(false)
  await click(button(label))
  expect(confirmed).toHaveBeenCalledWith(question)
  expect(onAudience).not.toHaveBeenCalled()
  await click(button(label))
  expect(onAudience).toHaveBeenCalledWith(audience)
})

it('a draft has no such button: Publish decides that', async () => {
  await show(list({ status: 'draft', people: null }))
  await click(line())
  expect(screen.queryByRole('button', { name: /just for us|with everyone/ })).toBeNull()
})

it('who it is for can’t be changed in a diary that is read-only; removing still works', async () => {
  await show(list(), { disabled: true })
  await click(line())
  expect(button('Make it just for us')).toBeDisabled()
  expect(button('Remove Kate')).toBeEnabled()
})

it('asks again when the tags, who it is for or the photos sent change', async () => {
  const { rerender } = await show(list())
  for (const over of [{ tags: [] }, { tags: [], sends: 1 }]) {
    entries.whoCanSee.mockClear()
    rerender(element(over))
    await act(async () => {})
    expect(entries.whoCanSee).toHaveBeenCalledTimes(1)
  }
  entries.whoCanSee.mockResolvedValue(list({ status: 'just_us', people: null }))
  rerender(element({ tags: [], sends: 1, status: 'just_us' }))
  expect(line()).toHaveTextContent(/^Who can see this$/) // never the old answer
  await act(async () => {})
  expect(line()).toHaveTextContent('Who can see this: you and the people who can edit this diary')
})

it('an older answer never replaces a newer one', async () => {
  const answers: ((l: WhoCanSeeList) => void)[] = []
  entries.whoCanSee.mockImplementation(() => new Promise((ok) => { answers.push(ok) }))
  const { rerender } = render(element())
  rerender(element({ tags: [] }))
  await act(async () => answers[1](list({ people: 3, outside: [] })))
  await act(async () => answers[0](list()))
  expect(line()).toHaveTextContent('Who can see this: 3 people')
})

it('the page is told when the other parent changed who it is for meanwhile', async () => {
  const listening = jest.fn()
  const stop = onShowEntry('e1', listening)
  await show(list())
  entries.whoCanSee.mockResolvedValue(list({ status: 'just_us', people: null }))
  await click(line())
  expect(listening).toHaveBeenCalledTimes(1)
  // Not "Loading…" for ever when the page can't be asked again.
  expect(within(panel()).getByText(/This could not be loaded/)).toBeInTheDocument()
  await click(button('Try again'))
  expect(listening).toHaveBeenCalledTimes(2)
  stop()
})

it('asks again when a notice about the entry is tapped, once', async () => {
  await show(list())
  entries.whoCanSee.mockClear()
  entries.whoCanSee.mockResolvedValue(list({ status: 'just_us', people: null })) // tells the page: no loop
  await act(async () => showEntry('e1'))
  expect(entries.whoCanSee).toHaveBeenCalledTimes(1)
})

it('a friend can’t see it while the owner deletes their account', async () => {
  await show(edits({ people: 3, outside: [{ person: kate, tagged_by: 'Sam', by_you: false, can_see_now: false }] }))
  expect(line()).toHaveTextContent(/^Who can see this: 3 people$/)
  await click(line())
  expect(screen.getByText('Kate · tagged by Sam · can’t see it now')).toBeInTheDocument()
})

it('who it is for can be changed when the list doesn’t load', async () => {
  entries.whoCanSee.mockRejectedValue(new Error('offline'))
  render(element())
  await click(line())
  await click(button('Make it just for us'))
  expect(onAudience).toHaveBeenCalledWith('us')
})

it('a 404 for any other reason isn’t a tag that is gone', async () => {
  await show(list())
  await click(line())
  entries.untag.mockRejectedValue(new ApiError(404, 'not_found', 'not_found'))
  await click(button('Remove Kate'))
  expect(screen.getByRole('alert')).toBeInTheDocument()
  expect(onTags).not.toHaveBeenCalled()
})

it('says when it could not be loaded, and tries again', async () => {
  entries.whoCanSee.mockRejectedValue(new Error('offline'))
  render(element())
  await act(async () => {})
  expect(line()).toHaveTextContent(/^Who can see this$/)
  await click(line())
  expect(within(panel()).getByText(/This could not be loaded/)).toBeInTheDocument()
  entries.whoCanSee.mockResolvedValue(list())
  await click(button('Try again'))
  expect(line()).toHaveTextContent('4 people')
  expect(part('In the diary').getByText('Mary')).toBeInTheDocument()
})

it('opens when it is led to, from a deleted comment here or from the Feed', async () => {
  const { unmount } = await show(list())
  await act(async () => showTags('e1'))
  expect(line()).toHaveAttribute('aria-expanded', 'true')
  expect(line()).toHaveFocus()
  await act(async () => showTags('e1'))
  expect(line()).toHaveAttribute('aria-expanded', 'true')
  unmount()
  window.location.hash = '#tags'
  await show(list())
  expect(line()).toHaveAttribute('aria-expanded', 'true')
  window.location.hash = ''
})

/** Row 152: everybody from outside the diary who is tagged in it, on its Share page. */
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { OutsidePeople } from '@/components/OutsidePeople'
import { api, ApiError, type Outsider } from '@/lib/api'

jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: { entries: { untag: jest.fn() }, sharing: { outside: jest.fn(), removeOutside: jest.fn() } },
}))

const sharing = api.sharing as jest.Mocked<typeof api.sharing>
const entries = api.entries as jest.Mocked<typeof api.entries>
const at = (id: string, title: string | null, entry_date: string, can_see_now = true) => ({ entry_id: id, title, entry_date, can_see_now })
const kate: Outsider = {
  person: { id: 'k', name: 'Kate', avatar: { kind: 'initial' } },
  entries: [at('e3', 'Lake', '2026-05-01'), at('e2', 'Party plan', '2026-04-01', false), at('e1', null, '2026-03-01')],
}
const leo: Outsider = { person: { id: 'l', name: 'Leo', avatar: { kind: 'initial' } }, entries: [at('e3', 'Lake', '2026-05-01')] }

async function show(people: Outsider[]) {
  sharing.outside.mockResolvedValue(people)
  const page = render(<OutsidePeople diaryId="d1" members="" />)
  await act(async () => {})
  return page
}
const button = (name: string | RegExp) => screen.getByRole('button', { name })
const click = async (el: HTMLElement) => act(async () => { fireEvent.click(el) })
let confirmed: jest.SpyInstance

beforeEach(() => {
  jest.resetAllMocks()
  confirmed = jest.spyOn(window, 'confirm').mockReturnValue(true)
})

it('counts each person’s entries, and opens to them', async () => {
  await show([kate, leo])
  expect(screen.getByRole('heading', { name: 'From outside the diary' })).toBeInTheDocument()
  expect(button('Leo: 1 entry')).toHaveAttribute('aria-expanded', 'false')
  await click(button('Kate: 3 entries'))
  const list = within(screen.getByRole('list', { name: 'Entries Kate is tagged in' }))
  expect(list.getAllByRole('listitem').map((li) => li.textContent)).toEqual([
    'Lake · May 1, 2026Remove', 'Party plan · Apr 1, 2026 · can’t see it nowRemove', '(no title) · Mar 1, 2026Remove',
  ])
  expect(list.getByRole('link', { name: /Lake/ })).toHaveAttribute('href', '/entries/e3')
  await click(button('Kate: 3 entries'))
  expect(screen.queryByRole('list', { name: /Kate/ })).toBeNull()
})

it('removes from one entry, after asking', async () => {
  await show([kate, leo])
  await click(button('Kate: 3 entries'))
  confirmed.mockReturnValueOnce(false)
  await click(button('Remove Kate from Lake'))
  expect(confirmed).toHaveBeenCalledWith('Kate will no longer be able to open this entry. Anything they saved stays with them.')
  expect(entries.untag).not.toHaveBeenCalled()
  await click(button('Remove Kate from Lake'))
  expect(entries.untag).toHaveBeenCalledWith('e3', 'k')
  expect(button('Kate: 2 entries')).toBeInTheDocument()
  expect(button('Leo: 1 entry')).toBeInTheDocument()
})

it('somebody removed from their last entry leaves the list', async () => {
  await show([leo])
  await click(button('Leo: 1 entry'))
  expect(screen.queryByRole('button', { name: /from all/ })).toBeNull() // one entry: Remove is enough
  await click(button('Remove Leo from Lake'))
  expect(screen.getByText('Nobody from outside the diary is tagged in it.')).toBeInTheDocument()
})

it('removes from all, and says what that doesn’t do', async () => {
  await show([kate, leo])
  await click(button('Kate: 3 entries'))
  await click(button('Remove Kate from all'))
  expect(confirmed).toHaveBeenCalledWith(
    'Remove Kate from all 3 entries? They won’t be able to open any of them. Anything they saved stays with them. This doesn’t remove them from your friends.',
  )
  expect(sharing.removeOutside).toHaveBeenCalledWith('d1', 'k')
  expect(screen.queryByText(/Kate/)).toBeNull()
  expect(button('Leo: 1 entry')).toBeInTheDocument()
})

it('gone already counts as removed; any other failure says so and keeps them', async () => {
  await show([kate])
  await click(button('Kate: 3 entries'))
  sharing.removeOutside.mockRejectedValueOnce(new Error('offline'))
  await click(button('Remove Kate from all'))
  expect(screen.getByRole('alert')).toHaveTextContent('That was not changed. Try again.')
  expect(button('Kate: 3 entries')).toBeInTheDocument()
  entries.untag.mockRejectedValueOnce(new ApiError(404, 'not_tagged', 'not_tagged'))
  await click(button('Remove Kate from Lake'))
  expect(screen.queryByRole('alert')).toBeNull()
  expect(button('Kate: 2 entries')).toBeInTheDocument()
})

it('says who else can see something: whoever has a link', async () => {
  await show([])
  expect(screen.getByText(/open for anybody who has the link/)).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Wish lists' })).toHaveAttribute('href', '/diaries/d1/wish-lists')
  expect(screen.getByRole('link', { name: 'invitations' })).toHaveAttribute('href', '/diaries/d1/invitations')
})

it('a failure is said here, and can be tried again', async () => {
  sharing.outside.mockRejectedValueOnce(new Error('offline'))
  render(<OutsidePeople diaryId="d1" members="" />)
  await act(async () => {})
  expect(screen.getByText(/This could not be loaded/)).toBeInTheDocument()
  sharing.outside.mockResolvedValue([leo])
  await click(button('Try again'))
  expect(button('Leo: 1 entry')).toBeInTheDocument()
})

it('asks again when somebody joined or left the diary', async () => {
  const { rerender } = await show([kate, leo])
  sharing.outside.mockResolvedValue([leo])
  rerender(<OutsidePeople diaryId="d1" members="k" />)
  await act(async () => {})
  expect(screen.queryByText(/Kate/)).toBeNull()
})

it('a 404 for any other reason isn’t a tag that is gone', async () => {
  await show([leo])
  await click(button('Leo: 1 entry'))
  entries.untag.mockRejectedValue(new ApiError(404, 'not_found', 'not_found'))
  await click(button('Remove Leo from Lake'))
  expect(screen.getByRole('alert')).toBeInTheDocument()
  expect(button('Leo: 1 entry')).toBeInTheDocument()
})

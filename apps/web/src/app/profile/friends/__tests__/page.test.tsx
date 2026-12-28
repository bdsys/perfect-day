import { act, fireEvent, render, screen, within } from '@testing-library/react'
import FriendsPage from '../page'
import { api, ApiError } from '@/lib/api'

jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: {
    auth: { updateProfile: jest.fn() },
    friends: { list: jest.fn(), remove: jest.fn(), makeLink: jest.fn(), turnOffLink: jest.fn() },
    people: { avatar: jest.fn().mockResolvedValue(new Blob()) },
  },
}))
jest.mock('@/components/AppHeader', () => ({ __esModule: true, default: () => <header /> }))
const mockRefreshUser = jest.fn().mockResolvedValue(undefined)
let mockUser: { id: string } | null
jest.mock('@/lib/auth-context', () => ({
  useAuth: () => ({ user: mockUser, loading: false, refreshUser: mockRefreshUser }),
}))
const mockReplace = jest.fn()
jest.mock('next/navigation', () => {
  const router = { replace: (to: string) => mockReplace(to) }
  return { useRouter: () => router }
})

const f = api.friends as unknown as Record<string, jest.Mock>
const initial = { kind: 'initial' as const }
const KATE = { id: 'k', name: 'Kate', avatar: initial, has_name: true, diaries: [{ id: 'd1', name: 'Emma’s Diary', yours: true }] }
const SAM = { id: 's', name: 'Sam', avatar: initial, has_name: true, diaries: [{ id: 'd2', name: 'Leo’s Diary', yours: false }] }
const JOE = { id: 'j', name: 'Joe', avatar: initial, has_name: true, diaries: [] }
const LINK = { id: 'l1', token: 'friend-tok', expires_at: '2027-01-04T12:00:00Z' }
const fail = (status: number, code: string) => new ApiError(status, code, code)

beforeEach(() => {
  jest.clearAllMocks()
  mockUser = { id: 'u1' }
  f.list.mockResolvedValue({ friends: [KATE, SAM, JOE], links: [] })
  f.remove.mockResolvedValue(undefined)
  f.turnOffLink.mockResolvedValue(undefined)
  f.makeLink.mockResolvedValue(LINK)
})

const show = async () => {
  render(<FriendsPage />)
  await act(async () => {})
}
const click = async (name: string | RegExp) => {
  await act(async () => { fireEvent.click(screen.getByRole('button', { name })) })
}

it('lists your friends and the diaries you share, either way', async () => {
  await show()
  const rows = screen.getAllByRole('listitem').map((li) => li.textContent)
  expect(rows[0]).toContain('In Emma’s Diary')
  expect(rows[1]).toContain('Shares Leo’s Diary with you')
  expect(rows[2]).toMatch(/Joe\s*Remove$/)
})

it('a friend without a name is told apart', async () => {
  f.list.mockResolvedValue({ friends: [{ ...KATE, name: 'Someone', has_name: false }], links: [] })
  await show()
  expect(screen.getByRole('listitem')).toHaveTextContent('Hasn’t filled in their name yet')
})

it('says what friends can see', async () => {
  await show()
  expect(screen.getByText(/They see nothing of yours until you share it\./)).toBeInTheDocument()
})

it('nobody yet: says how it starts', async () => {
  f.list.mockResolvedValue({ friends: [], links: [] })
  await show()
  expect(screen.getByText(/Nobody yet\./)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Add someone' })).toBeInTheDocument()
})

it('Add someone makes a link to copy and says how it works', async () => {
  const writeText = jest.fn().mockResolvedValue(undefined)
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
  await show()
  await click('Add someone')
  expect(screen.getByLabelText('Friend link')).toHaveValue('http://localhost/s/friend-tok')
  expect(screen.getByText(/It works for one person, until Jan 4/)).toBeInTheDocument()
  await click('Copy link')
  expect(writeText).toHaveBeenCalledWith('http://localhost/s/friend-tok')
  expect(screen.getByRole('button', { name: 'Copied' })).toBeInTheDocument()
})

it('asks for a name first when you have none, then makes the link', async () => {
  f.makeLink.mockRejectedValueOnce(fail(409, 'display_name_required'))
  ;(api.auth.updateProfile as jest.Mock).mockResolvedValue({})
  await show()
  await click('Add someone')
  fireEvent.change(screen.getByLabelText('Your name, as your friends will see it'), { target: { value: 'Andrew' } })
  await click('Save and make link')
  expect(api.auth.updateProfile).toHaveBeenCalledWith({ display_name: 'Andrew' })
  expect(screen.getByLabelText('Friend link')).toBeInTheDocument()
})

it.each([
  ['too_many_friend_links', 'You have 20 links waiting. Turn one off first.'],
  ['too_many_friends', 'You have 200 friends, which is the most there can be.'],
])('%s is said in words', async (code, words) => {
  f.makeLink.mockRejectedValue(fail(409, code))
  await show()
  await click('Add someone')
  expect(screen.getByRole('alert')).toHaveTextContent(words)
})

it('a waiting link can be turned off', async () => {
  f.list.mockResolvedValue({ friends: [], links: [LINK] })
  await show()
  await click('Turn off')
  expect(f.turnOffLink).toHaveBeenCalledWith('l1')
  expect(screen.queryByLabelText('Friend link')).toBeNull()
})

it('a link somebody used meanwhile is no error: the list shows them', async () => {
  f.list.mockResolvedValueOnce({ friends: [], links: [LINK] })
  f.turnOffLink.mockRejectedValue(fail(404, 'not_found'))
  await show()
  await click('Turn off')
  expect(screen.queryByRole('alert')).toBeNull()
  expect(screen.getByText('Kate')).toBeInTheDocument()
})

const askToRemove = async (name: string) => {
  await show()
  await click(`Remove ${name}`)
  return within(screen.getByRole('group', { name: `Remove ${name} from your friends?` }))
}
const press = async (q: ReturnType<typeof within>, name: string) => {
  await act(async () => { fireEvent.click(q.getByRole('button', { name })) })
}

it('removing a friend says they lose your diaries, and does so by default', async () => {
  const q = await askToRemove('Kate')
  expect(f.remove).not.toHaveBeenCalled()
  expect(q.getByText('They won’t be able to open Emma’s Diary any more. Photos they saved stay with them.')).toBeInTheDocument()
  expect(q.getByRole('checkbox', { name: 'Let Kate keep what you’ve shared' })).not.toBeChecked()
  await press(q, 'Remove')
  expect(f.remove).toHaveBeenCalledWith('k', false, false)
  expect(screen.queryByText('Kate')).toBeNull()
})

it('the box lets them keep the diaries', async () => {
  const q = await askToRemove('Kate')
  fireEvent.click(q.getByRole('checkbox'))
  expect(q.getByText('They can still open Emma’s Diary. You can change that on its Sharing page.')).toBeInTheDocument()
  await press(q, 'Remove')
  expect(f.remove).toHaveBeenCalledWith('k', true, false)
})

it('a friend you share nothing with has no box; what they share with you stays', async () => {
  const q = await askToRemove('Sam')
  expect(q.queryByRole('checkbox')).toBeNull()
  expect(q.getByText('You can still open Leo’s Diary, until you leave it.')).toBeInTheDocument()
  await press(q, 'Remove')
  expect(f.remove).toHaveBeenCalledWith('s', false, false)
})

describe('pages sent by name open by their link', () => {
  const SENT = { ...JOE, sent_pages: ['Party at the pool'] }

  it('says so, and changes no link unless asked', async () => {
    f.list.mockResolvedValue({ friends: [SENT], links: [] })
    const q = await askToRemove('Joe')
    expect(q.getByText('They can still open ‘Party at the pool’, like anyone who has its link.')).toBeInTheDocument()
    expect(q.getByRole('checkbox', { name: 'Also give ‘Party at the pool’ a new link' })).not.toBeChecked()
    await press(q, 'Remove')
    expect(f.remove).toHaveBeenCalledWith('j', false, false)
  })

  it('the box gives new links, and says who needs them', async () => {
    f.list.mockResolvedValue({ friends: [{ ...SENT, sent_pages: ['Party at the pool', 'Nora turns 6'] }], links: [] })
    const q = await askToRemove('Joe')
    fireEvent.click(q.getByRole('checkbox', { name: 'Also give ‘Party at the pool’ and ‘Nora turns 6’ new links' }))
    expect(q.getByText('The old links stop working for everyone who has them. Friends you sent them to by name find the new ones in their bell; anyone else needs them sent again.')).toBeInTheDocument()
    await press(q, 'Remove')
    expect(f.remove).toHaveBeenCalledWith('j', false, true)
  })

  it('says when no link could be renewed, and looks again', async () => {
    f.list.mockResolvedValue({ friends: [SENT], links: [] })
    const q = await askToRemove('Joe')
    fireEvent.click(q.getByRole('checkbox', { name: /Also give/ }))
    f.remove.mockRejectedValue(fail(409, 'sent_pages_changed'))
    await press(q, 'Remove')
    expect(screen.getByRole('alert')).toHaveTextContent(/^Nothing was changed: .* make a new link on the page itself\.$/)
    expect(f.list).toHaveBeenCalledTimes(2)
  })

  it('letting them keep what you’ve shared leaves the links alone', async () => {
    f.list.mockResolvedValue({ friends: [{ ...KATE, sent_pages: ['Party at the pool'] }], links: [] })
    const q = await askToRemove('Kate')
    fireEvent.click(q.getByRole('checkbox', { name: /Also give/ }))
    fireEvent.click(q.getByRole('checkbox', { name: /keep what you’ve shared/ }))
    expect(q.queryByRole('checkbox', { name: /Also give/ })).toBeNull()
    await press(q, 'Remove')
    expect(f.remove).toHaveBeenCalledWith('k', true, false)
  })
})

it('Cancel changes nothing', async () => {
  const q = await askToRemove('Kate')
  await press(q, 'Cancel')
  expect(f.remove).not.toHaveBeenCalled()
  expect(screen.queryByRole('group', { name: /Remove Kate/ })).toBeNull()
  expect(screen.getByText('Kate')).toBeInTheDocument()
})

it('a removal that failed keeps the friend and says so', async () => {
  f.remove.mockRejectedValue(fail(503, 'x'))
  await press(await askToRemove('Kate'), 'Remove')
  expect(screen.getByText('Kate')).toBeInTheDocument()
  expect(screen.getByRole('alert')).toBeInTheDocument()
})

it('can be tried again when the list does not load', async () => {
  f.list.mockRejectedValueOnce(new Error('offline'))
  await show()
  await click('Try again')
  expect(screen.getByText('Kate')).toBeInTheDocument()
})

it('says that entries they are tagged in close too, and the box keeps those (row 148)', async () => {
  f.list.mockResolvedValue({ friends: [{ ...KATE, tagged_entries: 2 }, { ...JOE, tagged_entries: 1 }], links: [] })
  const q = await askToRemove('Kate')
  expect(q.getByText('They won’t be able to open Emma’s Diary and 2 entries they’re tagged in any more. Photos they saved stay with them.')).toBeInTheDocument()
  fireEvent.click(q.getByRole('checkbox', { name: 'Let Kate keep what you’ve shared' }))
  expect(q.getByText('They can still open Emma’s Diary and 2 entries they’re tagged in. You can change that on its Sharing page and on each entry.')).toBeInTheDocument()
})

it('a friend with a tag and no diary has the box too', async () => {
  f.list.mockResolvedValue({ friends: [{ ...JOE, tagged_entries: 1 }], links: [] })
  const q = await askToRemove('Joe')
  expect(q.getByText('They won’t be able to open 1 entry they’re tagged in any more. Photos they saved stay with them.')).toBeInTheDocument()
  fireEvent.click(q.getByRole('checkbox'))
  expect(q.getByText('They can still open 1 entry they’re tagged in. You can change that on the entry.')).toBeInTheDocument()
  await press(q, 'Remove')
  expect(f.remove).toHaveBeenCalledWith('j', true, false)
})

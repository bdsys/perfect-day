import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import SharingPage from '../page'
import { api, ApiError } from '@/lib/api'

jest.mock('@/components/OutsidePeople', () => ({ OutsidePeople: () => null }))
jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return {
    ...actual,
    api: {
      diaries: { get: jest.fn() },
      auth: { myPlan: jest.fn(), updateProfile: jest.fn() },
      sharing: {
        invite: jest.fn(),
        invitations: jest.fn(),
        revoke: jest.fn(),
        newLink: jest.fn(),
        members: jest.fn(),
        setRole: jest.fn(),
        remove: jest.fn(),
        addFriend: jest.fn(),
      },
      friends: { list: jest.fn() },
    },
  }
})

const mockRefreshUser = jest.fn().mockResolvedValue(undefined)
jest.mock('@/lib/auth-context', () => {
  const value = { user: { id: 'u1', email: 'a@b.com' }, loading: false, refreshUser: () => mockRefreshUser() }
  return { useAuth: () => value }
})

const mockReplace = jest.fn()
const mockPush = jest.fn()
const mockRouter = { push: mockPush, replace: mockReplace }
jest.mock('next/navigation', () => ({
  useRouter: () => mockRouter,
  useParams: () => ({ diaryId: 'diary-1' }),
}))

const PLAN = { plan_name: 'Free', people_per_diary: 3, editors: false, last_looked: false }
const DIARY = {
  id: 'diary-1', name: 'Emma diary', role: 'owner', owner_name: 'Me', people: { used: 2, limit: 3 },
}
const PENDING = {
  id: 'inv-1', invited_email: 'gran@x.com', role: 'viewer', status: 'pending',
  expires_at: '2026-11-29T12:00:00Z', token: null,
}
const EXPIRED = { ...PENDING, id: 'inv-2', invited_email: 'old@x.com', status: 'expired' }
const MEMBER = { user_id: 'u2', name: 'Mom', email: 'mom@x.com', role: 'viewer', effective_role: 'viewer', last_looked: null }

function setup(over: { diary?: object; plan?: object; invitations?: object[]; members?: object[] } = {}) {
  ;(api.diaries.get as jest.Mock).mockResolvedValue({ ...DIARY, ...over.diary })
  ;(api.auth.myPlan as jest.Mock).mockResolvedValue({ ...PLAN, ...over.plan })
  ;(api.sharing.invitations as jest.Mock).mockResolvedValue(over.invitations ?? [PENDING, EXPIRED])
  ;(api.sharing.members as jest.Mock).mockResolvedValue(over.members ?? [MEMBER])
}

const friend = (id: string, name: string) => ({ id, name, has_name: true, avatar: { kind: 'initial' }, diaries: [] })

beforeEach(() => {
  jest.clearAllMocks()
  ;(api.friends.list as jest.Mock).mockResolvedValue({ friends: [], links: [] })
  setup()
})

describe('sharing with a friend (row 147)', () => {
  const FAMILY = { plan: { plan_name: 'Family', people_per_diary: null, editors: true } }
  beforeEach(() => {
    ;(api.friends.list as jest.Mock).mockResolvedValue({
      friends: [friend('u2', 'Mom'), friend('u3', 'Kate')], links: [],
    })
    ;(api.sharing.addFriend as jest.Mock).mockResolvedValue({ ...MEMBER, user_id: 'u3', name: 'Kate' })
  })

  it('offers the friends who are not in the diary yet, and one tap shares it', async () => {
    render(<SharingPage />)
    const button = await screen.findByRole('button', { name: 'Share with Kate' })
    expect(screen.queryByRole('button', { name: 'Share with Mom' })).not.toBeInTheDocument()
    expect(screen.getByText(/They can save your photos, and a saved copy can't be taken back\./)).toBeInTheDocument()
    ;(api.sharing.members as jest.Mock).mockResolvedValue([MEMBER, { ...MEMBER, user_id: 'u3', name: 'Kate' }])
    fireEvent.click(button)
    await waitFor(() => expect(api.sharing.addFriend).toHaveBeenCalledWith('diary-1', 'u3', 'viewer'))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Share with Kate' })).not.toBeInTheDocument())
    expect(screen.getByText('Kate · Viewer')).toBeInTheDocument()
  })

  it('on Family the friend can be made an editor', async () => {
    setup(FAMILY)
    render(<SharingPage />)
    fireEvent.change(await screen.findByLabelText('A friend you pick is a'), { target: { value: 'editor' } })
    fireEvent.click(screen.getByRole('button', { name: 'Share with Kate' }))
    await waitFor(() => expect(api.sharing.addFriend).toHaveBeenCalledWith('diary-1', 'u3', 'editor'))
  })

  it('offers them at the limit while an invite holds a place: it may be theirs', async () => {
    setup({ diary: { people: { used: 3, limit: 3 } }, invitations: [PENDING] })
    render(<SharingPage />)
    expect(await screen.findByRole('button', { name: 'Share with Kate' })).toBeInTheDocument()
    expect(screen.getByText('Free plan: 3 people per diary.')).toBeInTheDocument()
  })

  it('does not offer a friend without a name, and says why', async () => {
    ;(api.friends.list as jest.Mock).mockResolvedValue({
      friends: [{ ...friend('u3', 'Someone'), has_name: false }, friend('u4', 'Ana')], links: [],
    })
    render(<SharingPage />)
    expect(await screen.findByRole('button', { name: 'Share with Ana' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Share with Someone' })).not.toBeInTheDocument()
    expect(screen.getByText('A friend who hasn’t filled in their name yet isn’t shown here.')).toBeInTheDocument()
  })

  it('offers nobody at the limit, or when the friends do not load', async () => {
    setup({ diary: { people: { used: 3, limit: 3 } }, invitations: [EXPIRED] })
    const { unmount } = render(<SharingPage />)
    await screen.findByText('Free plan: 3 people per diary.')
    expect(screen.queryByRole('button', { name: 'Share with Kate' })).not.toBeInTheDocument()
    unmount()
    setup()
    ;(api.friends.list as jest.Mock).mockRejectedValue(new Error('offline'))
    render(<SharingPage />)
    expect(await screen.findByRole('button', { name: 'Make invite link' })).toBeInTheDocument()
    expect(screen.queryByText(/Share with/)).not.toBeInTheDocument()
  })
})

describe('SharingPage', () => {
  it('shows the heading and counter', async () => {
    render(<SharingPage />)
    expect(await screen.findByRole('heading', { name: 'Sharing' })).toBeInTheDocument()
    expect(screen.getByText('Shared with 2 of 3 people')).toBeInTheDocument()
  })

  it('shows the counter without a limit', async () => {
    setup({ diary: { people: { used: 1, limit: null } }, plan: { people_per_diary: null, editors: true } })
    render(<SharingPage />)
    expect(await screen.findByText('Shared with 1 person')).toBeInTheDocument()
  })

  it('sends a non-owner to the diary', async () => {
    setup({ diary: { role: 'editor' } })
    render(<SharingPage />)
    await waitFor(() => expect(mockReplace).toHaveBeenCalledWith('/diaries/diary-1'))
  })

  it('replaces the form with the limit note at the limit', async () => {
    setup({ diary: { people: { used: 3, limit: 3 } } })
    render(<SharingPage />)
    expect(await screen.findByText('Free plan: 3 people per diary.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Upgrade/ })).toHaveAttribute('href', '/plans')
    expect(screen.queryByRole('button', { name: 'Make invite link' })).not.toBeInTheDocument()
  })

  it('says a saved photo cannot be taken back, before inviting', async () => {
    render(<SharingPage />)
    expect(
      await screen.findByText("People you invite can save your photos, and a saved copy can't be taken back."),
    ).toBeInTheDocument()
  })

  it('hides the Role select off Family and shows it on Family', async () => {
    const { unmount } = render(<SharingPage />)
    await screen.findByLabelText('Email')
    expect(screen.queryByLabelText('Role')).not.toBeInTheDocument()
    unmount()
    setup({ plan: { plan_name: 'Family', people_per_diary: null, editors: true } })
    render(<SharingPage />)
    expect(await screen.findByLabelText('Role')).toBeInTheDocument()
  })

  it('makes an invite link and copies it', async () => {
    ;(api.sharing.invite as jest.Mock).mockResolvedValue({ ...PENDING, invited_email: 'new@x.com', token: 'tok123' })
    const writeText = jest.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    render(<SharingPage />)
    fireEvent.change(await screen.findByLabelText('Email'), { target: { value: 'new@x.com' } })
    fireEvent.click(screen.getByRole('button', { name: 'Make invite link' }))
    expect(await screen.findByText('Invite link for new@x.com. It works once, for 7 days.')).toBeInTheDocument()
    expect(api.sharing.invite).toHaveBeenCalledWith('diary-1', 'new@x.com', 'viewer')
    expect(api.sharing.invitations).toHaveBeenCalledTimes(2)
    fireEvent.click(screen.getByRole('button', { name: 'Copy link' }))
    expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/invite/tok123`)
  })

  it('offers Share only when the browser can share', async () => {
    ;(api.sharing.invite as jest.Mock).mockResolvedValue({ ...PENDING, token: 'tok123' })
    const share = jest.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'share', { value: share, configurable: true })
    render(<SharingPage />)
    fireEvent.change(await screen.findByLabelText('Email'), { target: { value: 'gran@x.com' } })
    fireEvent.click(screen.getByRole('button', { name: 'Make invite link' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Share…' }))
    expect(share).toHaveBeenCalledWith({ url: `${window.location.origin}/invite/tok123` })
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    delete (navigator as any).share
  })

  it.each([
    [new ApiError(409, 'm', 'already_invited'), 'That person already has an invite. Use New link to send it again.'],
    [new ApiError(409, 'm', 'already_member'), 'That person already has access.'],
    [new ApiError(400, 'm', 'cannot_invite_self'), "That's your own address."],
    [new ApiError(403, 'm', 'tier_limit', { source: 'people', limit: 3 }), 'Free plan: 3 people per diary.'],
    [new ApiError(500, 'Boom'), 'Boom'],
  ])('shows the error copy', async (err, copy) => {
    ;(api.sharing.invite as jest.Mock).mockRejectedValue(err)
    render(<SharingPage />)
    fireEvent.change(await screen.findByLabelText('Email'), { target: { value: 'x@x.com' } })
    fireEvent.click(screen.getByRole('button', { name: 'Make invite link' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(copy)
  })

  it('lists pending and expired invites; New link shows the link block', async () => {
    ;(api.sharing.newLink as jest.Mock).mockResolvedValue({ ...PENDING, token: 'fresh' })
    render(<SharingPage />)
    const row = (await screen.findByText(/gran@x\.com · Viewer · expires/)).closest('li') as HTMLElement
    expect(screen.getByText(/old@x\.com · Viewer · Expired/)).toBeInTheDocument()
    fireEvent.click(within(row).getByRole('button', { name: 'New link' }))
    expect(await screen.findByText('Invite link for gran@x.com. It works once, for 7 days.')).toBeInTheDocument()
    expect(api.sharing.newLink).toHaveBeenCalledWith('diary-1', 'inv-1')
  })

  it('Cancel invite revokes and refreshes', async () => {
    ;(api.sharing.revoke as jest.Mock).mockResolvedValue(undefined)
    render(<SharingPage />)
    const row = (await screen.findByText(/gran@x\.com · Viewer · expires/)).closest('li') as HTMLElement
    fireEvent.click(within(row).getByRole('button', { name: 'Cancel invite' }))
    await waitFor(() => expect(api.sharing.revoke).toHaveBeenCalledWith('diary-1', 'inv-1'))
    await waitFor(() => expect(api.sharing.invitations).toHaveBeenCalledTimes(2))
  })

  it('Remove confirms, then removes the person', async () => {
    ;(api.sharing.remove as jest.Mock).mockResolvedValue(undefined)
    const confirm = jest.spyOn(window, 'confirm').mockReturnValue(true)
    render(<SharingPage />)
    expect(await screen.findByText('Mom · Viewer')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }))
    expect(confirm).toHaveBeenCalledWith("Remove Mom? They won't see Emma diary any more.")
    await waitFor(() => expect(api.sharing.remove).toHaveBeenCalledWith('diary-1', 'u2'))
    confirm.mockRestore()
  })

  it('on Family the role is a select that changes the role', async () => {
    setup({ plan: { plan_name: 'Family', people_per_diary: null, editors: true } })
    ;(api.sharing.setRole as jest.Mock).mockResolvedValue({ ...MEMBER, role: 'editor' })
    render(<SharingPage />)
    const select = await screen.findByLabelText('Role for Mom')
    fireEvent.change(select, { target: { value: 'editor' } })
    await waitFor(() => expect(api.sharing.setRole).toHaveBeenCalledWith('diary-1', 'u2', 'editor'))
  })

  it('shows "Editor — needs Family" for an editor who acts as a viewer', async () => {
    setup({ members: [{ ...MEMBER, role: 'editor', effective_role: 'viewer' }] })
    render(<SharingPage />)
    expect(await screen.findByText('Mom · Editor — needs Family')).toBeInTheDocument()
  })
})

describe('an owner without a name (row 125)', () => {
  const needsName = new ApiError(409, 'display_name_required', 'display_name_required', { caller_is_owner: true })
  const made = { ...PENDING, invited_email: 'new@x.com', token: 'tok' }
  const nameBox = () => screen.findByLabelText('What should the family call you?')

  it('is asked once, then the invite link is made', async () => {
    const invite = api.sharing.invite as jest.Mock
    invite.mockRejectedValueOnce(needsName).mockResolvedValueOnce(made)
    ;(api.auth.updateProfile as jest.Mock).mockResolvedValue({})
    render(<SharingPage />)
    fireEvent.change(await screen.findByLabelText('Email'), { target: { value: 'new@x.com' } })
    fireEvent.click(screen.getByRole('button', { name: 'Make invite link' }))
    const box = await nameBox()
    expect(box).toHaveFocus()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    fireEvent.change(box, { target: { value: ' Sam ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save and make link' }))
    expect(await screen.findByText('Invite link for new@x.com. It works once, for 7 days.')).toBeInTheDocument()
    expect(api.auth.updateProfile).toHaveBeenCalledWith({ display_name: 'Sam' })
    expect(invite.mock.calls).toEqual([['diary-1', 'new@x.com', 'viewer'], ['diary-1', 'new@x.com', 'viewer']])
    expect(mockRefreshUser).toHaveBeenCalled()
    expect(screen.queryByLabelText('What should the family call you?')).not.toBeInTheDocument()
  })

  it('is asked for a new link too', async () => {
    const newLink = api.sharing.newLink as jest.Mock
    newLink.mockRejectedValueOnce(needsName).mockResolvedValueOnce({ ...made, invited_email: 'gran@x.com' })
    ;(api.auth.updateProfile as jest.Mock).mockResolvedValue({})
    render(<SharingPage />)
    fireEvent.click((await screen.findAllByRole('button', { name: 'New link' }))[0])
    fireEvent.change(await nameBox(), { target: { value: 'Sam' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save and make link' }))
    expect(await screen.findByText('Invite link for gran@x.com. It works once, for 7 days.')).toBeInTheDocument()
    expect(newLink.mock.calls).toEqual([['diary-1', 'inv-1'], ['diary-1', 'inv-1']])
  })

  it('still makes the link when only reloading the profile fails', async () => {
    ;(api.sharing.invite as jest.Mock).mockRejectedValueOnce(needsName).mockResolvedValueOnce(made)
    ;(api.auth.updateProfile as jest.Mock).mockResolvedValue({})
    mockRefreshUser.mockRejectedValueOnce(new Error('down'))
    render(<SharingPage />)
    fireEvent.change(await screen.findByLabelText('Email'), { target: { value: 'new@x.com' } })
    fireEvent.click(screen.getByRole('button', { name: 'Make invite link' }))
    fireEvent.change(await nameBox(), { target: { value: 'Sam' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save and make link' }))
    expect(await screen.findByText('Invite link for new@x.com. It works once, for 7 days.')).toBeInTheDocument()
  })

  it('keeps the address when the name is not saved, or they cancel', async () => {
    ;(api.sharing.invite as jest.Mock).mockRejectedValue(needsName)
    ;(api.auth.updateProfile as jest.Mock).mockRejectedValue(new Error('down'))
    render(<SharingPage />)
    fireEvent.change(await screen.findByLabelText('Email'), { target: { value: 'new@x.com' } })
    fireEvent.click(screen.getByRole('button', { name: 'Make invite link' }))
    fireEvent.change(await nameBox(), { target: { value: 'Sam' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save and make link' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Your name was not saved. Try again.')
    expect(await nameBox()).toHaveValue('Sam')
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByLabelText('What should the family call you?')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Email')).toHaveValue('new@x.com')
    expect(api.sharing.invite).toHaveBeenCalledTimes(1)
  })
})

describe('when each person last looked', () => {
  const PLAN_LINE = 'Seeing when each person last looked is on Plus and Family.'
  const PLUS = { plan_name: 'Plus', people_per_diary: 10, last_looked: true }

  it.each([
    ['today', 'Today'],
    ['this_week', 'This week'],
    ['this_month', 'Earlier this month'],
    ['before_this_month', 'Not this month'],
    ['not_yet', 'Not yet'],
  ])('says %s as "%s"', async (last_looked, words) => {
    setup({ plan: PLUS, members: [{ ...MEMBER, last_looked }] })
    render(<SharingPage />)
    const row = (await screen.findByText('Mom · Viewer')).closest('li')!
    expect(within(row).getByText(`Last looked: ${words}`)).toBeInTheDocument()
    expect(screen.queryByText(PLAN_LINE)).not.toBeInTheDocument()
  })

  it('shows it beside the role choice on Family too', async () => {
    setup({
      plan: { ...PLUS, plan_name: 'Family', people_per_diary: null, editors: true },
      members: [{ ...MEMBER, last_looked: 'not_yet' }],
    })
    render(<SharingPage />)
    const row = (await screen.findByLabelText('Role for Mom')).closest('li')!
    expect(within(row).getByText('Last looked: Not yet')).toBeInTheDocument()
  })

  it('on Free says once which plans have it, and nothing per person', async () => {
    setup({ members: [MEMBER, { ...MEMBER, user_id: 'u3', name: 'Joe' }] })
    render(<SharingPage />)
    expect(await screen.findByText(PLAN_LINE)).toBeInTheDocument()
    expect(screen.queryByText(/Last looked:/)).not.toBeInTheDocument()
  })

  it('on Free stays quiet with nobody in the diary, or beside the people limit', async () => {
    setup({ members: [] })
    const { unmount } = render(<SharingPage />)
    await screen.findByRole('heading', { name: 'Sharing' })
    expect(screen.queryByText(PLAN_LINE)).not.toBeInTheDocument()
    unmount()
    setup({ diary: { people: { used: 3, limit: 3 } } })
    render(<SharingPage />)
    expect(await screen.findByText('Free plan: 3 people per diary.')).toBeInTheDocument()
    expect(screen.queryByText(PLAN_LINE)).not.toBeInTheDocument()
  })
})

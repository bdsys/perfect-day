import { act, render, screen, fireEvent, waitFor } from '@testing-library/react'
import SendPhotos from '../SendPhotos'
import { api, ApiError } from '@/lib/api'
import { showEntry } from '@/lib/talk'

jest.mock('../PhotoThumbnail', () => ({
  PhotoThumbnail: ({ photoId }: { photoId: string }) => <span>thumb {photoId}</span>,
}))
jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return {
    ...actual,
    api: {
      photoShares: { list: jest.fn(), create: jest.fn(), turnOff: jest.fn() },
      auth: { updateProfile: jest.fn() },
      friends: { list: jest.fn() },
    },
  }
})
jest.mock('@/lib/auth-context', () => ({ useAuth: () => ({ refreshUser: () => Promise.resolve() }) }))

const list = api.photoShares.list as jest.Mock
const create = api.photoShares.create as jest.Mock
const turnOff = api.photoShares.turnOff as jest.Mock
const friendList = api.friends.list as jest.Mock
const updateProfile = api.auth.updateProfile as jest.Mock

/** Open the panel and tick the first *n* photos. */
async function pick(n: number) {
  fireEvent.click(screen.getByRole('button', { name: 'Send photos' }))
  const boxes = await screen.findAllByRole('checkbox')
  boxes.slice(0, n).forEach((b) => fireEvent.click(b))
  return boxes
}

const share = (over = {}) => ({
  id: 's1', url_token: 'tok', photo_count: 2, expires_at: '2026-12-11T10:00:00Z',
  state: 'open', opened_by_name: null, opened_at: null, ...over,
})
const ids = (n: number) => Array.from({ length: n }, (_, i) => `p${i + 1}`)

beforeEach(() => {
  jest.clearAllMocks()
  list.mockResolvedValue([])
  friendList.mockResolvedValue({ friends: [], links: [] })
  jest.spyOn(window, 'confirm').mockReturnValue(true)
})

describe('SendPhotos', () => {
  it('nothing_is_ticked_to_start', async () => {
    // Sending is permanent and leaves the family: every photo is a deliberate pick.
    render(<SendPhotos entryId="e1" photoIds={ids(3)} readOnly={false} plan={null} />)
    fireEvent.click(screen.getByRole('button', { name: 'Send photos' }))
    const boxes = await screen.findAllByRole('checkbox')
    expect(boxes.filter((b) => (b as HTMLInputElement).checked)).toHaveLength(0)
    expect(screen.getByRole('button', { name: 'Make link' })).toBeDisabled()
  })

  it('more_than_twenty_cannot_be_ticked', async () => {
    render(<SendPhotos entryId="e1" photoIds={ids(22)} readOnly={false} plan={null} />)
    const boxes = await pick(20)
    expect(boxes).toHaveLength(22)
    expect(boxes.filter((b) => (b as HTMLInputElement).checked)).toHaveLength(20)
    expect(boxes[21]).toBeDisabled()
    expect(screen.getByText('You can send up to 20 photos in one link.')).toBeInTheDocument()
    fireEvent.click(boxes[0])
    expect(boxes[21]).toBeEnabled()
  })

  it('makes_link_and_shows_copy_url', async () => {
    create.mockResolvedValue(share())
    render(<SendPhotos entryId="e1" photoIds={ids(2)} readOnly={false} plan={null} />)
    await pick(2)
    fireEvent.click(screen.getByRole('button', { name: 'Make link' }))
    await waitFor(() => expect(create).toHaveBeenCalledWith('e1', ['p1', 'p2']))
    expect(await screen.findByDisplayValue(`${window.location.origin}/s/tok`)).toBeInTheDocument()
    expect(screen.getByText('For one person. Whoever opens it first gets the photos.')).toBeInTheDocument()
  })

  it('an_open_link_can_be_copied_again_after_a_reload', async () => {
    list.mockResolvedValue([share({ url_token: 'old' })])
    const writeText = jest.fn().mockResolvedValue(undefined)
    Object.assign(navigator, { clipboard: { writeText } })
    render(<SendPhotos entryId="e1" photoIds={ids(2)} readOnly={false} plan={null} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Copy link' }))
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/s/old`))
  })

  it('asks_for_a_name_then_makes_the_link', async () => {
    create
      .mockRejectedValueOnce(new ApiError(409, 'display_name_required', 'display_name_required', { caller_is_owner: true }))
      .mockResolvedValueOnce(share())
    updateProfile.mockResolvedValue({})
    render(<SendPhotos entryId="e1" photoIds={ids(1)} readOnly={false} plan={null} />)
    await pick(1)
    fireEvent.click(screen.getByRole('button', { name: 'Make link' }))
    const name = await screen.findByLabelText('Your name, as people with the link will see it')
    fireEvent.change(name, { target: { value: 'Andrew' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save and make link' }))
    await waitFor(() => expect(updateProfile).toHaveBeenCalledWith({ display_name: 'Andrew' }))
    expect(await screen.findByDisplayValue(`${window.location.origin}/s/tok`)).toBeInTheDocument()
    expect(create).toHaveBeenCalledTimes(2)
  })

  it('shows_opened_by', async () => {
    list.mockResolvedValue([
      share({ state: 'opened', url_token: null, opened_by_name: 'Jane Smith', opened_at: '2026-12-05T18:00:00Z' }),
      share({ id: 's2' }),
    ])
    render(<SendPhotos entryId="e1" photoIds={ids(2)} readOnly={false} plan={null} />)
    expect(await screen.findByText('Opened by Jane Smith on 5 Dec')).toBeInTheDocument()
    expect(screen.getByText('Not opened yet')).toBeInTheDocument()
  })

  it('turn_off', async () => {
    list.mockResolvedValueOnce([share()]).mockResolvedValueOnce([share({ state: 'off', url_token: null })])
    turnOff.mockResolvedValue(undefined)
    const onChanged = jest.fn()
    render(<SendPhotos entryId="e1" photoIds={ids(2)} readOnly={false} plan={null} onChanged={onChanged} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Turn off' }))
    await waitFor(() => expect(turnOff).toHaveBeenCalledWith('s1'))
    expect(await screen.findByText('Turned off')).toBeInTheDocument()
    expect(onChanged).toHaveBeenCalledTimes(1)
  })

  it('a_new_link_turned_off_elsewhere_is_no_longer_offered', async () => {
    list.mockResolvedValueOnce([])
    create.mockResolvedValue(share())
    render(<SendPhotos entryId="e1" photoIds={ids(1)} readOnly={false} plan={null} />)
    fireEvent.click(screen.getByRole('button', { name: 'Send photos' }))
    fireEvent.click(await screen.findByRole('checkbox'))
    fireEvent.click(screen.getByRole('button', { name: 'Make link' }))
    expect(await screen.findByLabelText('Link')).toBeInTheDocument()
    list.mockResolvedValue([share({ state: 'off', url_token: null })])
    act(() => showEntry('e1')) // from "Who can see this"
    expect(await screen.findByText('Turned off')).toBeInTheDocument()
    expect(screen.queryByLabelText('Link')).toBeNull()
  })

  it('the_plan_limit_is_said_plainly', async () => {
    create.mockRejectedValue(new ApiError(403, 'tier_limit', 'tier_limit', { source: 'photo_share', limit: 3 }))
    render(<SendPhotos entryId="e1" photoIds={ids(1)} readOnly={false} plan={null} />)
    await pick(1)
    fireEvent.click(screen.getByRole('button', { name: 'Make link' }))
    expect(await screen.findByText(
      'Your plan keeps 3 unopened photo links at a time. Turn one off, or wait for one to be opened.',
    )).toBeInTheDocument()
  })
})

describe('to a friend by name (row 147)', () => {
  const kate = { id: 'k', name: 'Kate', avatar: null, has_name: true, diaries: [] }
  const nameless = { id: 'n', name: 'Someone', avatar: null, has_name: false, diaries: [] }
  const sent = share({ state: 'sent', url_token: null, opened_by_name: 'Kate', opened_at: '2026-12-28T10:00:00Z' })
  const toKate = () => screen.findByRole('button', { name: 'Send to Kate' })

  beforeEach(() => friendList.mockResolvedValue({ friends: [kate, nameless], links: [] }))

  it('sends the ticked photos, and says to whom', async () => {
    create.mockResolvedValue(sent)
    render(<SendPhotos entryId="e1" photoIds={ids(3)} readOnly={false} plan={null} />)
    fireEvent.click(screen.getByRole('button', { name: 'Send photos' }))
    expect(await toKate()).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Send to Someone' })).toBeNull()
    fireEvent.click(screen.getAllByRole('checkbox')[1])
    fireEvent.click(await toKate())
    await waitFor(() => expect(create).toHaveBeenCalledWith('e1', ['p2'], 'k'))
    expect(await screen.findByText('Sent to Kate on 28 Dec')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Copy link|Turn off/ })).toBeNull()
  })

  it('says when there is no room, and keeps the photos ticked', async () => {
    create.mockRejectedValue(new ApiError(409, 'friend_box_full', 'friend_box_full'))
    render(<SendPhotos entryId="e1" photoIds={ids(3)} readOnly={false} plan={null} />)
    await pick(1)
    fireEvent.click(await toKate())
    expect(await screen.findByText('Kate has no room for these photos right now. Nothing was sent.')).toBeInTheDocument()
    expect(screen.getAllByRole('checkbox')[0]).toBeChecked()
  })

  it('starts with nothing ticked again after a send', async () => {
    create.mockResolvedValue(sent)
    render(<SendPhotos entryId="e1" photoIds={ids(3)} readOnly={false} plan={null} />)
    await pick(2)
    fireEvent.click(await toKate())
    await screen.findByText('Sent to Kate on 28 Dec')
    fireEvent.click(screen.getByRole('button', { name: 'Send photos' }))
    const boxes = await screen.findAllByRole('checkbox')
    expect(boxes.filter((b) => (b as HTMLInputElement).checked)).toHaveLength(0)
  })

  it('says when they have no name any more', async () => {
    create.mockRejectedValue(new ApiError(409, 'friend_has_no_name', 'friend_has_no_name'))
    render(<SendPhotos entryId="e1" photoIds={ids(3)} readOnly={false} plan={null} />)
    await pick(1)
    fireEvent.click(await toKate())
    expect(await screen.findByText('They haven’t filled in their name yet.')).toBeInTheDocument()
  })

  it('looks again when the bell leads to the entry already on screen', async () => {
    render(<SendPhotos entryId="e1" photoIds={ids(3)} readOnly={false} plan={null} />)
    await waitFor(() => expect(list).toHaveBeenCalledTimes(1))
    list.mockResolvedValue([sent])
    act(() => showEntry('e1'))
    expect(await screen.findByText('Sent to Kate on 28 Dec')).toBeInTheDocument()
  })

  it('asks the sender for a name, then sends to the same friend', async () => {
    create.mockRejectedValueOnce(new ApiError(409, 'display_name_required', 'display_name_required')).mockResolvedValueOnce(sent)
    updateProfile.mockResolvedValue({})
    render(<SendPhotos entryId="e1" photoIds={ids(3)} readOnly={false} plan={null} />)
    await pick(1)
    fireEvent.click(await toKate())
    fireEvent.change(await screen.findByRole('textbox'), { target: { value: 'Sam' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save and send' }))
    await waitFor(() => expect(create).toHaveBeenLastCalledWith('e1', ['p1'], 'k'))
  })
})

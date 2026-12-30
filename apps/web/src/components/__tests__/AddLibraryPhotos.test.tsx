import { useState } from 'react'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { AddLibraryPhotos } from '../AddLibraryPhotos'
import { SendLibraryPhotos } from '../SendLibraryPhotos'
import { api, ApiError, type LibraryPhoto, type PhotoPlaces } from '../../lib/api'

jest.mock('../../lib/auth-context', () => ({ useAuth: () => ({ refreshUser: jest.fn().mockResolvedValue(undefined) }) }))
jest.mock('../../lib/api', () => ({
  ...jest.requireActual('../../lib/api'),
  api: {
    photoLibrary: { places: jest.fn(), send: jest.fn() },
    photos: { attachToEntry: jest.fn() },
    entries: { create: jest.fn() },
    friends: { list: jest.fn() },
    auth: { updateProfile: jest.fn() },
  },
}))
const places = api.photoLibrary.places as jest.Mock
const send = api.photoLibrary.send as jest.Mock
const attach = api.photos.attachToEntry as jest.Mock
const create = api.entries.create as jest.Mock
const friends = api.friends.list as jest.Mock

const photo = (id: string, day: string | null, over: Partial<LibraryPhoto> = {}): LibraryPhoto => ({
  id, mime_type: 'image/jpeg', bytes: 1, taken_at: day && new Date(`${day}T12:00:00`).toISOString(),
  lat: null, lon: null, source: 'upload', finalized_at: '', created_at: '', deleted_at: null, has_thumbnail: true,
  entries: 0, just_us: false, loose: false, date_changed: false, own_taken_at: null, ...over,
})
const TWO = [photo('a', '2026-12-14'), photo('b', '2026-12-14')]
const place = (over = {}) => ({
  id: 'e1', title: 'Zoo', entry_date: '2026-12-14', entry_end_date: null, diary_id: 'd1', diary_name: 'Nora', room: null, ...over,
})
const press = (name: string | RegExp) => act(async () => { fireEvent.click(screen.getByRole('button', { name })) })
const refused = (code: string, status = 409, details = {}) => new ApiError(status, code, code, details)

beforeEach(() => {
  jest.resetAllMocks()
  attach.mockResolvedValue({})
  create.mockResolvedValue({ id: 'new' })
  places.mockResolvedValue({ entries: [place()], diaries: [{ id: 'd1', name: 'Nora' }] } satisfies PhotoPlaces)
  friends.mockResolvedValue({ friends: [{ id: 'eve', name: 'Eve', has_name: true }] })
  send.mockImplementation((ids: string[]) => Promise.resolve({ sent: ids.length, already: 0 }))
})

describe('adding to an entry', () => {
  const show = async (photos = TWO) => {
    const on = { onBack: jest.fn(), onAdded: jest.fn(), onSome: jest.fn() }
    function Library() {
      const [made, setMade] = useState<ReadonlyMap<string, string>>(new Map())
      return <AddLibraryPhotos photos={photos} made={made} onMade={(key, id) => setMade(new Map(made).set(key, id))} {...on} />
    }
    render(<Library />)
    await act(async () => {})
    return on
  }

  it('asks for entries near the day most of the photos are of', async () => {
    await show([photo('x', '2026-12-01'), ...TWO, photo('n', null)])
    expect(places).toHaveBeenCalledWith('2026-12-14', '')
  })

  it('adds them one after another, in order, and says where they are', async () => {
    const { onAdded } = await show()
    await press(/^Zoo/)
    expect(attach.mock.calls).toEqual([['e1', 'a'], ['e1', 'b']])
    expect(onAdded).toHaveBeenCalledWith({ entryId: 'e1', title: 'Zoo', added: 2, missing: 0 })
  })

  it('a new entry for that day, named by day, and by diary when there are several', async () => {
    places.mockResolvedValue({ entries: [], diaries: [{ id: 'd1', name: 'Nora' }, { id: 'd2', name: 'Max' }] })
    const { onAdded } = await show()
    await press('New entry on December 14 in Max')
    expect(create).toHaveBeenCalledWith('d2', { entry_date: '2026-12-14' })
    expect(attach.mock.calls).toEqual([['new', 'a'], ['new', 'b']])
    expect(onAdded).toHaveBeenCalledWith(expect.objectContaining({ entryId: 'new', title: null }))
  })

  it('trying again after a new entry was made does not make a second one', async () => {
    attach.mockRejectedValueOnce(new Error('offline'))
    await show()
    await press('New entry on December 14')
    expect(screen.getByRole('alert')).toHaveTextContent('Couldn’t add them. They’re still ticked: try again.')
    await press('New entry on December 14')
    expect(create).toHaveBeenCalledTimes(1)
    expect(attach).toHaveBeenLastCalledWith('new', 'b')
  })

  it('photos without a date go on an entry for today', async () => {
    await show([photo('n', null)])
    expect(places).toHaveBeenCalledWith(null, '')
    expect(screen.getByRole('button', { name: 'New entry today' })).toBeInTheDocument()
  })

  it('when only some fit it says how many, and the rest stay ticked', async () => {
    attach.mockResolvedValueOnce({}).mockRejectedValueOnce(refused('tier_limit', 403, { source: 'photo' }))
    const { onSome, onAdded } = await show()
    await press(/^Zoo/)
    expect(screen.getByRole('alert')).toHaveTextContent('Added 1 of 2 to Zoo. The rest are still ticked.')
    expect(onSome).toHaveBeenCalledWith(['a'])
    expect(onAdded).not.toHaveBeenCalled()
  })

  it('one deleted in another tab is left out, and it says so', async () => {
    attach.mockRejectedValueOnce(refused('photo_not_found', 404))
    const { onAdded } = await show()
    await press(/^Zoo/)
    expect(onAdded).toHaveBeenCalledWith(expect.objectContaining({ added: 1, missing: 1 }))
  })

  it('a full entry can’t be picked', async () => {
    places.mockResolvedValue({ entries: [place({ room: 0 })], diaries: [{ id: 'd1', name: 'Nora' }] })
    await show()
    expect(screen.getByRole('button', { name: /^Zoo/ })).toBeDisabled()
    expect(screen.getByRole('button', { name: /^Zoo/ })).toHaveTextContent('No room for more photos')
  })

  it('searches after a pause, and says when nothing is found', async () => {
    jest.useFakeTimers()
    await show()
    places.mockResolvedValue({ entries: [], diaries: [] })
    fireEvent.change(screen.getByRole('searchbox', { name: 'Find an entry' }), { target: { value: 'snow' } })
    expect(places).toHaveBeenCalledTimes(1)
    await act(async () => { await jest.advanceTimersByTimeAsync(400) })
    expect(places).toHaveBeenLastCalledWith('2026-12-14', 'snow')
    expect(screen.getByText('No entries found.')).toBeInTheDocument()
    jest.useRealTimers()
  })

  it('no diary they can add to', async () => {
    places.mockResolvedValue({ entries: [], diaries: [] })
    await show()
    expect(screen.getByText('There’s no diary you can add photos to.')).toBeInTheDocument()
  })
})

describe('sending to a friend', () => {
  const show = async (photos = TWO) => {
    const on = { onBack: jest.fn(), onSent: jest.fn() }
    render(<SendLibraryPhotos photos={photos} {...on} />)
    await act(async () => {})
    return on
  }

  it('says it can’t be taken back before anything is sent, then sends', async () => {
    const { onSent } = await show()
    expect(screen.getByText(/gets their own copy at once, without the place.*can’t be taken back/)).toBeInTheDocument()
    expect(send).not.toHaveBeenCalled()
    await press('Send to Eve')
    expect(send).toHaveBeenCalledWith(['a', 'b'], 'eve')
    expect(onSent).toHaveBeenCalledWith('Sent 2 photos to Eve.')
  })

  it.each([
    [{ sent: 1, already: 1 }, 'Sent 1 photo to Eve. They already have the other one.'],
    [{ sent: 2, already: 3 }, 'Sent 2 photos to Eve. They already have the other 3.'],
    [{ sent: 0, already: 2 }, 'Eve already has these photos.'],
  ])('%j: %s', async (answer, said) => {
    send.mockResolvedValue(answer)
    const { onSent } = await show()
    await press('Send to Eve')
    expect(onSent).toHaveBeenCalledWith(said)
  })

  it('warns about a photo of a "Just for us" entry, and doesn’t stop it', async () => {
    await show([photo('a', null, { just_us: true, entries: 1 }), photo('b', null)])
    expect(screen.getByText('1 of these is on an entry that is “Just for us”.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send to Eve' })).toBeEnabled()
  })

  it('more than 20 says so before', async () => {
    await show(Array.from({ length: 22 }, (_, i) => photo(`p${i}`, null)))
    expect(screen.getByText('You can send 20 at a time. Untick 2 to go on.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Send to Eve' })).toBeNull()
  })

  it('without friends it leads to where they are added', async () => {
    friends.mockResolvedValue({ friends: [] })
    await show()
    expect(screen.getByRole('link', { name: 'Friends and family' })).toHaveAttribute('href', '/profile/friends')
  })

  it.each([
    ['friend_box_full', 'Eve has no room for these photos right now. Nothing was sent.'],
    ['not_a_friend', 'You and Eve aren’t friends any more.'],
    ['not_found', 'Some of these photos aren’t in your library any more. Nothing was sent.'],
    ['boom', 'That was not sent. Try again.'],
  ])('%s: %s', async (code, said) => {
    send.mockRejectedValue(refused(code))
    await show()
    await press('Send to Eve')
    expect(screen.getByRole('alert')).toHaveTextContent(said)
  })

  it('asks for a name first when the sender has none', async () => {
    send.mockRejectedValueOnce(refused('display_name_required'))
    const { onSent } = await show()
    await press('Send to Eve')
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Sam' } })
    await press('Save and send')
    expect(api.auth.updateProfile).toHaveBeenCalledWith({ display_name: 'Sam' })
    expect(onSent).toHaveBeenCalledWith('Sent 2 photos to Eve.')
  })
})

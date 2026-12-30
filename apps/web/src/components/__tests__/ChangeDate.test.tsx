import { act, fireEvent, render, screen } from '@testing-library/react'
import { ChangeDate } from '../ChangeDate'
import { api, ApiError, type LibraryPhoto } from '../../lib/api'

jest.mock('../../lib/api', () => ({
  ...jest.requireActual('../../lib/api'),
  api: { photoLibrary: { setDate: jest.fn(), ownDate: jest.fn() } },
}))
const setDate = api.photoLibrary.setDate as jest.Mock
const ownDate = api.photoLibrary.ownDate as jest.Mock

const photo = (id: string, at: string | null, over: Partial<LibraryPhoto> = {}): LibraryPhoto => ({
  id, mime_type: 'image/jpeg', bytes: 1, taken_at: at && new Date(at).toISOString(),
  lat: null, lon: null, source: 'upload', finalized_at: '', created_at: '', deleted_at: null, has_thumbnail: true,
  entries: 0, just_us: false, loose: true, date_changed: false, own_taken_at: null, ...over,
})
const onChanged = jest.fn()
const onBack = jest.fn()
const show = (...photos: LibraryPhoto[]) => render(<ChangeDate photos={photos} onBack={onBack} onChanged={onChanged} />)
const press = (name: string | RegExp) => act(async () => { fireEvent.click(screen.getByRole('button', { name })) })
const set = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })

beforeEach(() => {
  jest.resetAllMocks()
  setDate.mockResolvedValue(undefined)
  ownDate.mockResolvedValue(undefined)
})

it('starts with the photo’s day and time, and has nothing to do until one changes', () => {
  show(photo('a', '2026-12-14T20:30:05'))
  expect(screen.getByLabelText('Day')).toHaveValue('2026-12-14')
  expect(screen.getByLabelText('Time')).toHaveValue('20:30')
  expect(screen.getByRole('button', { name: 'Change date' })).toBeDisabled()
})

it('another day keeps the time, to the second', async () => {
  show(photo('a', '2026-12-14T20:30:05'))
  set('Day', '2010-06-03')
  await press('Change date')
  expect(setDate).toHaveBeenCalledWith(['a'], '2010-06-03', null)
  expect(onChanged).toHaveBeenCalledWith('Moved to Thursday, June 3, 2010.')
})

it('another time', async () => {
  show(photo('a', '2026-12-14T20:30:05'))
  set('Time', '08:15')
  await press('Change date')
  expect(setDate).toHaveBeenCalledWith(['a'], '2026-12-14', '08:15')
})

it('a photo without a date needs a day; its time may stay empty', async () => {
  show(photo('a', null))
  expect(screen.getByRole('button', { name: 'Change date' })).toBeDisabled()
  set('Day', '2010-06-03')
  await press('Change date')
  expect(setDate).toHaveBeenCalledWith(['a'], '2010-06-03', null)
})

it('several: one day, and each keeps its own time', () => {
  show(photo('a', '2026-12-14T20:30:05'), photo('b', '2026-12-13T09:00:00'))
  expect(screen.getByLabelText('Day')).toHaveValue('')
  expect(screen.queryByLabelText('Time')).toBeNull()
  expect(screen.getByText(/Each keeps its own time of day/)).toBeInTheDocument()
})

it('says that it may move on its entries, only if it is on one', () => {
  const { unmount } = show(photo('a', '2026-12-14T20:30:05'))
  expect(screen.queryByText(/On an entry/)).toBeNull()
  unmount()
  show(photo('a', '2026-12-14T20:30:05', { entries: 2 }))
  expect(screen.getByText('On an entry, photos are in the order they were taken, so it may move there too.')).toBeInTheDocument()
})

it.each([['1825-12-31'], [new Date(Date.now() + 3 * 86_400_000).toISOString().slice(0, 10)]])('not on %s', async (day) => {
  show(photo('a', null))
  set('Day', day)
  await press('Change date')
  expect(setDate).not.toHaveBeenCalled()
  expect(screen.getByRole('alert')).toHaveTextContent('Pick a day from 1826 until tomorrow.')
})

it('puts the photo’s own date back, and says what that is', async () => {
  show(photo('a', '2010-06-03T12:00:00', { date_changed: true, own_taken_at: new Date('2026-12-14T20:30:05').toISOString() }))
  expect(screen.getByText(/The photo itself says Monday, December 14, 2026/)).toBeInTheDocument()
  await press('Use the photo’s own date')
  expect(ownDate).toHaveBeenCalledWith(['a'])
  expect(onChanged).toHaveBeenCalledWith('The photo has its own date again.')
})

it('of several, only those that were changed', async () => {
  show(photo('a', '2010-06-03T12:00:00', { date_changed: true }), photo('b', '2010-06-03T12:00:00'))
  await press('Use their own dates')
  expect(ownDate).toHaveBeenCalledWith(['a'])
  expect(onChanged).toHaveBeenCalledWith('1 photo has its own date again.')
})

it.each([
  ['not_found', 'Some of these photos aren’t in your library any more. Nothing was changed.'],
  ['bad_day', 'Pick a day from 1826 until tomorrow.'],
  ['other', 'Couldn’t change the date. Try again.'],
])('says why it failed: %s', async (code, said) => {
  setDate.mockRejectedValue(new ApiError(422, code, code))
  show(photo('a', null))
  set('Day', '2010-06-03')
  await press('Change date')
  expect(screen.getByRole('alert')).toHaveTextContent(said)
  expect(onChanged).not.toHaveBeenCalled()
  expect(screen.getByLabelText('Day')).toHaveValue('2010-06-03')
})

it('200 at a time', () => {
  show(...Array.from({ length: 203 }, (_, i) => photo(`p${i}`, null)))
  expect(screen.getByText('You can change 200 at a time. Untick 3 to go on.')).toBeInTheDocument()
  expect(screen.queryByLabelText('Day')).toBeNull()
})

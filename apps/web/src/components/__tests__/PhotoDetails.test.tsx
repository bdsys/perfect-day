import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { PhotoDetails } from '../PhotoDetails'
import { PhotoLightbox } from '../PhotoLightbox'
import { api, type LibraryPhoto } from '../../lib/api'

jest.mock('../../lib/usePhotoBlob', () => ({ usePhotoBlob: () => ({ src: 'blob:x', error: false }) }))
jest.mock('../../lib/api', () => ({
  ...jest.requireActual('../../lib/api'),
  api: { photoLibrary: { entriesOf: jest.fn(), setDate: jest.fn(), ownDate: jest.fn() } },
}))
const setDate = api.photoLibrary.setDate as jest.Mock
const entriesOf = api.photoLibrary.entriesOf as jest.Mock

const photo = (over: Partial<LibraryPhoto> = {}): LibraryPhoto => ({
  id: 'a', mime_type: 'image/jpeg', bytes: 2_430_000, taken_at: new Date('2026-12-14T20:30:05').toISOString(),
  lat: null, lon: null, source: 'upload', finalized_at: '', created_at: '', deleted_at: null, has_thumbnail: true,
  entries: 1, just_us: false, loose: false, date_changed: false, own_taken_at: null, ...over,
})
const onClose = jest.fn()
const onIndex = jest.fn()
const box = (p: LibraryPhoto) => (
  <PhotoLightbox photoIds={['z', p.id, 'c']} index={1} onIndexChange={onIndex} onClose={onClose}
    details={<PhotoDetails photo={p} onChanged={jest.fn()} />} />
)
const press = (name: string | RegExp) => act(async () => { fireEvent.click(screen.getByRole('button', { name })) })

beforeEach(() => {
  jest.resetAllMocks()
  entriesOf.mockResolvedValue([
    { id: 'e1', title: 'Zoo', entry_date: '2026-12-14', entry_end_date: null, diary_name: 'Nora' },
    { id: 'e2', title: null, entry_date: '2026-12-15', entry_end_date: null, diary_name: null },
  ])
})

it('asks for nothing until it is opened; then its date, size and entries', async () => {
  render(box(photo()))
  expect(entriesOf).not.toHaveBeenCalled()
  await press('Details')
  const panel = screen.getByRole('group', { name: 'Details' })
  expect(panel).toHaveTextContent('Monday, December 14, 2026')
  expect(panel).toHaveTextContent('8:30')
  expect(panel).toHaveTextContent('2.4 MB')
  // A friend who is only tagged isn't told whose diary it is.
  expect([...panel.querySelectorAll('small')].map((el) => el.textContent)).toEqual([
    'Monday, December 14, 2026 · Nora', 'Tuesday, December 15, 2026',
  ])
  const links = within(panel).getAllByRole('link')
  expect(links.map((a) => [a.textContent, a.getAttribute('href')])).toEqual([
    ['Zoo', '/entries/e1'], ['Untitled', '/entries/e2'],
  ])
})

it('without an entry to show it never says that there is one', async () => {
  entriesOf.mockResolvedValue([])
  render(box(photo({ entries: 0, loose: false })))
  await press('Details')
  expect(screen.getByText('Not on an entry you can open.')).toBeInTheDocument()
})

it('no date, a changed one, and entries that couldn’t be loaded', async () => {
  entriesOf.mockRejectedValue(new Error('offline'))
  const { rerender } = render(box(photo({ taken_at: null })))
  await press('Details')
  expect(screen.getByText('No date')).toBeInTheDocument()
  expect(screen.getByRole('alert')).toHaveTextContent('Couldn’t load the entries it is on.')
  rerender(box(photo({ date_changed: true })))
  expect(screen.getByText('You changed this date.')).toBeInTheDocument()
})

it('another photo’s entries are its own', async () => {
  const { rerender } = render(box(photo()))
  await press('Details')
  entriesOf.mockResolvedValue([])
  await act(async () => { rerender(box(photo({ id: 'b' }))) })
  expect(entriesOf).toHaveBeenLastCalledWith('b')
  expect(screen.queryByRole('link', { name: 'Zoo' })).toBeNull()
})

it('arrow keys, swipes and taps in it stay in it; Escape closes one thing at a time', async () => {
  render(box(photo()))
  await press('Details')
  await press('Change date')
  const day = screen.getByLabelText('Day')
  // Only the question, so that its buttons are in sight on a small phone.
  expect(screen.queryByRole('link', { name: 'Zoo' })).toBeNull()
  fireEvent.keyDown(day, { key: 'ArrowRight' })
  fireEvent.touchStart(day, { touches: [{ clientX: 300, clientY: 10 }] })
  fireEvent.touchEnd(day, { changedTouches: [{ clientX: 100, clientY: 10 }] })
  fireEvent.click(day)
  expect(onIndex).not.toHaveBeenCalled()
  expect(onClose).not.toHaveBeenCalled()
  await act(async () => { fireEvent.keyDown(day, { key: 'Escape' }) })
  expect(screen.queryByLabelText('Day')).toBeNull()
  const panel = screen.getByRole('group', { name: 'Details' })
  expect(panel).toHaveFocus()
  expect(screen.getByRole('link', { name: 'Zoo' })).toBeInTheDocument()
  await act(async () => { fireEvent.keyDown(panel, { key: 'Escape' }) })
  expect(screen.queryByRole('group', { name: 'Details' })).toBeNull()
  expect(onClose).not.toHaveBeenCalled()
  expect(screen.getByRole('button', { name: 'Details' })).toHaveFocus()
  await act(async () => { fireEvent.keyDown(document.activeElement!, { key: 'Escape' }) })
  expect(onClose).toHaveBeenCalledTimes(1)
})

const key = (name: string) => act(async () => { fireEvent.keyDown(document.activeElement!, { key: name }) })

it('right after "Change date" the keys are still its own', async () => {
  render(box(photo()))
  await press('Details')
  screen.getByRole('button', { name: 'Change date' }).focus()
  await press('Change date')
  await key('ArrowRight')
  await key('Escape')
  expect(onIndex).not.toHaveBeenCalled()
  expect(onClose).not.toHaveBeenCalled()
  expect(screen.queryByLabelText('Day')).toBeNull()
})

it('Escape while it is being saved does nothing, and a failure is still said', async () => {
  let fail = () => {}
  setDate.mockReturnValue(new Promise((_, no) => { fail = () => no(new Error('offline')) }))
  render(box(photo()))
  await press('Details')
  await press('Change date')
  fireEvent.change(screen.getByLabelText('Day'), { target: { value: '2010-06-03' } })
  screen.getByRole('button', { name: 'Change date' }).focus()
  await press('Change date')
  await key('Escape')
  expect(screen.getByLabelText('Day')).toBeInTheDocument()
  await act(async () => fail())
  expect(screen.getByRole('alert')).toHaveTextContent('Couldn’t change the date. Try again.')
  await key('ArrowRight')
  expect(onIndex).not.toHaveBeenCalled()
  await key('Escape')
  expect(screen.queryByLabelText('Day')).toBeNull()
  expect(onClose).not.toHaveBeenCalled()
})

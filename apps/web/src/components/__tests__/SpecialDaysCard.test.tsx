import { act, fireEvent, render, screen } from '@testing-library/react'
import { SpecialDaysCard } from '../SpecialDaysCard'
import { api, ApiError, type SpecialDay } from '@/lib/api'

jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return { ...actual, api: { specialDays: { suggested: jest.fn(), addEntry: jest.fn(), turn: jest.fn(), skip: jest.fn() } } }
})
const mockRefresh = jest.fn().mockResolvedValue(null)
jest.mock('@/lib/feed-summary', () => ({ useFeedSummary: () => ({ refresh: mockRefresh }) }))
const mockPush = jest.fn()
jest.mock('next/navigation', () => ({ useRouter: () => ({ push: mockPush }) }))

const { suggested, addEntry, turn, skip } = api.specialDays as unknown as Record<string, jest.Mock>

const eve: SpecialDay = { day: 'christmas_eve', name: 'Christmas Eve', date: '2027-12-24' }
const christmas: SpecialDay = { day: 'christmas_day', name: 'Christmas Day', date: '2027-12-25' }

beforeEach(() => {
  jest.clearAllMocks()
  suggested.mockResolvedValue({ days: [eve] })
  for (const m of [turn, skip]) m.mockResolvedValue(undefined)
  addEntry.mockResolvedValue({ entry_id: 'e1' })
})

const show = async () => {
  const view = render(<SpecialDaysCard diaryId="d1" />)
  await act(async () => {})
  return view
}
const button = (name: string) => screen.getByRole('button', { name })
const tap = (name: string) => act(async () => { fireEvent.click(button(name)) })
const comeBack = () => act(async () => { document.dispatchEvent(new Event('visibilitychange')) })

it('offers an entry, in plain words', async () => {
  await show()
  expect(screen.getByRole('region', { name: 'Special days' })).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'Christmas Eve' })).toBeInTheDocument()
  expect(screen.getByText('Add an entry for Friday, December 24?')).toBeInTheDocument()
})

it('two at once share the card, in the order given', async () => {
  suggested.mockResolvedValue({ days: [christmas, eve] })
  await show()
  expect(screen.getAllByRole('heading').map((h) => h.textContent)).toEqual(['Christmas Day', 'Christmas Eve'])
  expect(screen.getAllByRole('region')).toHaveLength(1)
})

it('shows nothing when there is nothing, or when it cannot load', async () => {
  suggested.mockResolvedValueOnce({ days: [] })
  expect((await show()).container).toBeEmptyDOMElement()
  suggested.mockRejectedValueOnce(new Error('down'))
  expect((await show()).container).toBeEmptyDOMElement()
})

it('Add entry makes it once, however fast you tap, and opens it', async () => {
  await show()
  await act(async () => {
    fireEvent.click(button('Add entry'))
    fireEvent.click(button('Add entry'))
  })
  expect(addEntry.mock.calls).toEqual([['d1', 'christmas_eve']])
  expect(mockPush.mock.calls).toEqual([['/entries/e1']])
  expect(mockRefresh).toHaveBeenCalled()
})

it('says when the entry could not be added, and can be tried again', async () => {
  addEntry.mockRejectedValueOnce(new Error('down'))
  await show()
  await tap('Add entry')
  expect(screen.getByRole('alert')).toHaveTextContent('Couldn’t add the entry. Try again.')
  await tap('Add entry')
  expect(screen.queryByRole('alert')).toBeNull()
  expect(mockPush).toHaveBeenCalledTimes(1)
})

it('left open past the last day, the row just goes', async () => {
  addEntry.mockRejectedValue(new ApiError(409, 'day_is_over'))
  await show()
  suggested.mockResolvedValue({ days: [] })
  await tap('Add entry')
  expect(screen.queryByRole('region')).toBeNull()
  expect(mockPush).not.toHaveBeenCalled()
})

it.each([
  ['Not this year', 'Not suggested again this year.', skip, ['christmas_eve', '2027-12-24', true], ['christmas_eve', '2027-12-24', false]],
  ['Don’t suggest again', 'Not suggested again.', turn, ['christmas_eve', false], ['christmas_eve', true]],
])('%s answers in place, with Undo', async (label, said, call, args, undoArgs) => {
  suggested.mockResolvedValue({ days: [christmas, eve] })
  await show()
  await act(async () => { fireEvent.click(screen.getAllByRole('button', { name: label })[1]) })
  expect(call.mock.calls).toEqual([args])
  expect(screen.getByRole('status')).toHaveTextContent(said)
  expect(screen.getAllByRole('button', { name: 'Add entry' })).toHaveLength(1) // the other day's
  expect(button('Undo')).toHaveFocus()
  // Coming back to the page doesn't take the Undo away.
  await comeBack()
  expect(suggested).toHaveBeenCalledTimes(1)
  await tap('Undo')
  expect(call.mock.calls[1]).toEqual(undoArgs)
  expect(screen.getAllByRole('button', { name: 'Add entry' })).toHaveLength(2)
})

it('an answer that was not saved stays unanswered', async () => {
  turn.mockRejectedValue(new Error('down'))
  await show()
  await tap('Don’t suggest again')
  expect(screen.getByRole('alert')).toHaveTextContent('Couldn’t save that. Try again.')
  expect(button('Add entry')).toBeEnabled()
})

it('back on the page it looks again', async () => {
  await show()
  suggested.mockResolvedValue({ days: [christmas] })
  await comeBack()
  expect(screen.getAllByRole('heading').map((h) => h.textContent)).toEqual(['Christmas Day'])
})

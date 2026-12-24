import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import CalendarsCard from '../CalendarsCard'
import { api, ApiError, type CalendarChoice, type CalendarChoices } from '@/lib/api'

jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: { diaries: { getCalendars: jest.fn(), setCalendars: jest.fn() } },
}))

const get = api.diaries.getCalendars as jest.Mock
const set = api.diaries.setCalendars as jest.Mock

function calendar(id: string, extra: Partial<CalendarChoice> = {}): CalendarChoice {
  return { id, name: id, main: false, shared: false, selected: false, problem: null, ...extra }
}

const main = calendar('primary', { name: 'sam@example.com', main: true, selected: true })
const family = calendar('Family')
const boss = calendar('Boss', { shared: true })

function choices(calendars = [main, family, boss], extra: Partial<CalendarChoices> = {}): CalendarChoices {
  return { calendar: 'connected', max: 10, calendars, ...extra }
}

async function show(scanEnabled = true) {
  render(<CalendarsCard diaryId="d1" scanEnabled={scanEnabled} />)
  await screen.findByRole('checkbox', { name: /sam@example.com/ })
}

const box = (name: RegExp) => screen.getByRole('checkbox', { name })
const saveButton = () => screen.getByRole('button', { name: 'Save calendars' })

beforeEach(() => {
  jest.resetAllMocks()
  get.mockResolvedValue(choices())
})

it('ticks only what the diary reads, and says which is main and which is shared', async () => {
  await show()
  expect(box(/sam@example.com.*Your main calendar/)).toBeChecked()
  expect(box(/Family/)).not.toBeChecked()
  expect(box(/Boss.*Shared with you/)).not.toBeChecked()
  expect(saveButton()).toBeDisabled()
})

it('changes nothing until it is saved, then sends every ticked calendar', async () => {
  set.mockResolvedValue(choices([main, { ...family, selected: true }, boss]))
  await show()
  fireEvent.click(box(/Family/))
  expect(set).not.toHaveBeenCalled()
  fireEvent.click(saveButton())
  expect(set).toHaveBeenCalledWith('d1', ['primary', 'Family'])
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Saved. New entries can take a few minutes.'))
  expect(saveButton()).toBeDisabled()
})

it('says what goes when one is unticked, before it is saved', async () => {
  get.mockResolvedValue(choices([main, { ...family, selected: true }, { ...boss, selected: true }]))
  await show()
  expect(screen.queryByText(/we delete the events/)).not.toBeInTheDocument()
  fireEvent.click(box(/Family/))
  expect(screen.getByText(/we delete the events we read from the calendar you unticked, except those in your entries/)).toBeInTheDocument()
  expect(set).not.toHaveBeenCalled()
  fireEvent.click(box(/Boss/))
  expect(screen.getByText(/from the calendars you unticked/)).toBeInTheDocument()
  fireEvent.click(box(/Family/))
  fireEvent.click(box(/Boss/))
  expect(screen.queryByText(/we delete the events/)).not.toBeInTheDocument()
})

it('says that nothing is read while Auto-scan is off', async () => {
  set.mockResolvedValue(choices([main, { ...family, selected: true }, boss]))
  await show(false)
  fireEvent.click(box(/Family/))
  fireEvent.click(saveButton())
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('when Auto-scan is on'))
})

it('refuses none, and too many', async () => {
  get.mockResolvedValue(choices([main, family, boss], { max: 2 }))
  await show()
  fireEvent.click(box(/sam@example.com/))
  expect(screen.getByRole('alert')).toHaveTextContent('Choose at least one calendar')
  expect(saveButton()).toBeDisabled()
  for (const name of [/sam@example.com/, /Family/, /Boss/]) fireEvent.click(box(name))
  expect(screen.getByRole('alert')).toHaveTextContent('up to 2 calendars')
  expect(saveButton()).toBeDisabled()
})

it('says what is wrong with a calendar', async () => {
  get.mockResolvedValue(choices([
    { ...main, name: null, problem: 'failed' }, { ...family, selected: true, problem: 'gone' },
  ]))
  render(<CalendarsCard diaryId="d1" scanEnabled />)
  expect(await screen.findByRole('checkbox', { name: /Main calendar.*keep trying/ })).toBeChecked()
  expect(box(/Family.*Untick it to stop seeing this/)).toBeChecked()
})

it.each([
  ['calendar_unknown', 422, /Reload the page/],
  ['calendar_not_connected', 409, /Reconnect it/],
  ['google_unavailable', 503, /Try again/],
])('keeps the ticks when saving fails: %s', async (code, status, text) => {
  set.mockRejectedValue(new ApiError(status, code, code))
  await show()
  fireEvent.click(box(/Family/))
  fireEvent.click(saveButton())
  expect(await screen.findByRole('alert')).toHaveTextContent(text)
  expect(box(/Family/)).toBeChecked()
})

it.each([
  ['none' as const, 'Connect it on the diary\'s page'],
  ['lost' as const, 'Reconnect it on the diary\'s page'],
])('links to the diary when Google is %s', async (state, name) => {
  get.mockResolvedValue(choices([], { calendar: state }))
  render(<CalendarsCard diaryId="d1" scanEnabled />)
  expect(await screen.findByRole('link', { name })).toHaveAttribute('href', '/diaries/d1')
})

it('can try again when Google did not answer', async () => {
  get.mockRejectedValueOnce(new ApiError(503, 'google_unavailable', 'google_unavailable'))
  render(<CalendarsCard diaryId="d1" scanEnabled />)
  fireEvent.click(await screen.findByRole('button', { name: 'Try again' }))
  expect(await screen.findByRole('checkbox', { name: /Family/ })).toBeInTheDocument()
})

it('shows nothing to someone who is not the owner', async () => {
  get.mockRejectedValue(new ApiError(403, 'forbidden', 'forbidden'))
  const { container } = render(<CalendarsCard diaryId="d1" scanEnabled />)
  await waitFor(() => expect(container).toBeEmptyDOMElement())
})

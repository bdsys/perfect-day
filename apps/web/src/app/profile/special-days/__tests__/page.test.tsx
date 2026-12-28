import { act, fireEvent, render, screen } from '@testing-library/react'
import SpecialDaysPage from '../page'
import { api } from '@/lib/api'

jest.mock('@/lib/api', () => ({ api: { specialDays: { list: jest.fn(), turn: jest.fn() } } }))
jest.mock('@/components/AppHeader', () => ({ __esModule: true, default: () => <header /> }))
const mockRefresh = jest.fn().mockResolvedValue(null)
jest.mock('@/lib/feed-summary', () => ({ useFeedSummary: () => ({ refresh: mockRefresh }) }))
let mockUser: { id: string } | null
jest.mock('@/lib/auth-context', () => ({ useAuth: () => ({ user: mockUser, loading: false }) }))
const mockReplace = jest.fn()
jest.mock('next/navigation', () => {
  const router = { replace: (to: string) => mockReplace(to) }
  return { useRouter: () => router }
})

const list = api.specialDays.list as jest.Mock
const turn = api.specialDays.turn as jest.Mock

beforeEach(() => {
  jest.clearAllMocks()
  mockUser = { id: 'u1' }
  turn.mockResolvedValue(undefined)
  list.mockResolvedValue({
    diaries: [],
    groups: [
      { name: 'Everybody starts with these', days: [{ day: 'christmas_eve', name: 'Christmas Eve', next_date: '2027-12-24', on: true }] },
      { name: 'Jewish', days: [{ day: 'purim', name: 'Purim', next_date: '2027-03-23', on: false }, { day: 'sukkot', name: 'Sukkot', next_date: null, on: false }] },
    ],
  })
})

const heading = (name: RegExp) => screen.getByRole('button', { name })
const show = async () => {
  render(<SpecialDaysPage />)
  await act(async () => {})
}
/** The page with the "Jewish" group, closed at first, opened. */
const showAll = async () => {
  await show()
  fireEvent.click(heading(/^Jewish/))
}
const box = (name: RegExp) => screen.getByRole('checkbox', { name })

it('the two everyday groups are open and the others closed (row 146)', async () => {
  list.mockResolvedValue({
    diaries: [],
    groups: ['Everybody starts with these', 'Around the year', 'Christian', 'More traditions'].map((name, i) => ({
      name, days: [{ day: `d${i}`, name: `Day ${i}`, next_date: null, on: false }],
    })),
  })
  await show()
  expect(screen.getAllByRole('button', { expanded: true }).map((b) => b.textContent)).toEqual(['Everybody starts with these', 'Around the year'])
  expect(screen.getAllByRole('button', { expanded: false }).map((b) => b.textContent)).toEqual(['Christian', 'More traditions'])
  expect(screen.getAllByRole('checkbox')).toHaveLength(2)
})

it('a heading opens and closes its group; closed, it says how many are on', async () => {
  await showAll()
  expect(heading(/^Jewish/)).toHaveAttribute('aria-expanded', 'true')
  await act(async () => { fireEvent.click(box(/Purim/)) })
  await act(async () => { fireEvent.click(box(/Sukkot/)) })
  expect(heading(/^Jewish/).textContent).toBe('Jewish')
  fireEvent.click(heading(/^Jewish/))
  expect(screen.queryByRole('checkbox', { name: /Purim/ })).toBeNull()
  expect(heading(/^Jewish/).textContent).toBe('Jewish · 2 on')
  fireEvent.click(heading(/^Jewish/))
  expect(box(/Purim/)).toBeChecked()
})

it('lists the groups, each day with its next date and a tick', async () => {
  await showAll()
  expect(screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)).toEqual(['Everybody starts with these', 'Jewish'])
  expect(screen.getByRole('region', { name: 'Jewish' })).toContainElement(box(/Purim/))
  expect(box(/Christmas Eve.*Fri, Dec 24, 2027/)).toBeChecked()
  expect(box(/Purim.*Tue, Mar 23, 2027/)).not.toBeChecked()
  expect(box(/^Sukkot$/)).toBeInTheDocument()
  expect(screen.getByText(/Only you see these choices/)).toBeInTheDocument()
})

it('leads to the settings of each diary with a child’s birthday', async () => {
  await show()
  expect(screen.queryByText(/child’s birthday/)).toBeNull()
  list.mockResolvedValue({ groups: [], diaries: [{ id: 'd1', name: 'Emma’s Diary' }, { id: 'd2', name: 'Leo’s Diary' }] })
  await show()
  expect(screen.getByText(/child’s birthday is chosen/).textContent).toBe(
    'A child’s birthday is chosen in their diary’s settings: Emma’s Diary, Leo’s Diary',
  )
  expect(screen.getByRole('link', { name: 'Leo’s Diary' })).toHaveAttribute('href', '/diaries/d2/settings')
})

it('saves a tick at once', async () => {
  await showAll()
  await act(async () => { fireEvent.click(box(/Purim/)) })
  expect(turn.mock.calls).toEqual([['purim', true]])
  expect(box(/Purim/)).toBeChecked()
  expect(mockRefresh).toHaveBeenCalledTimes(1)
})

it('two ticks at once: the one that fails goes back, the other stays', async () => {
  turn.mockImplementation((day: string) => (day === 'purim' ? Promise.reject(new Error('down')) : Promise.resolve()))
  await showAll()
  await act(async () => {
    fireEvent.click(box(/Purim/))
    fireEvent.click(box(/Christmas Eve/))
  })
  expect(box(/Purim/)).not.toBeChecked()
  expect(box(/Christmas Eve/)).not.toBeChecked()
  expect(turn.mock.calls).toEqual([['purim', true], ['christmas_eve', false]])
})

it('says when a tick was not saved', async () => {
  turn.mockRejectedValue(new Error('down'))
  await showAll()
  await act(async () => { fireEvent.click(box(/Purim/)) })
  expect(screen.getByRole('alert')).toHaveTextContent('Couldn’t save that. Try again.')
  expect(box(/Purim/)).toBeEnabled()
})

it('a list that does not load can be tried again', async () => {
  list.mockRejectedValueOnce(new Error('down'))
  await show()
  expect(screen.getByRole('alert')).toHaveTextContent('Special days could not be loaded.')
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Try again' })) })
  expect(box(/Christmas Eve/)).toBeInTheDocument()
})

it('signed out: to sign-in, and nothing is asked', async () => {
  mockUser = null
  await show()
  expect(mockReplace).toHaveBeenCalledWith('/login')
  expect(list).not.toHaveBeenCalled()
})

it('a tick that was not saved opens its group again to say so (row 146)', async () => {
  let fail!: (e: Error) => void
  turn.mockImplementation(() => new Promise((_, no) => { fail = no }))
  await showAll()
  await act(async () => { fireEvent.click(box(/Purim/)) })
  fireEvent.click(heading(/^Jewish/))
  await act(async () => { fail(new Error('down')) })
  expect(screen.getByRole('alert')).toHaveTextContent('Couldn’t save that. Try again.')
  expect(box(/Purim/)).not.toBeChecked()
})

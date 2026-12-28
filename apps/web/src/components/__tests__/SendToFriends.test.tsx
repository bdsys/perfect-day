import { act, fireEvent, render, screen } from '@testing-library/react'
import { SendToFriends } from '../SendToFriends'
import { api, ApiError } from '@/lib/api'

jest.mock('@/lib/api', () => ({ ...jest.requireActual('@/lib/api'), api: { friends: { list: jest.fn() } } }))
const list = api.friends.list as jest.Mock
const friend = (id: string, name: string, has_name = true) => ({ id, name, avatar: null, has_name, diaries: [] })
const show = (props = {}) =>
  act(async () => { render(<SendToFriends sentTo={[]} noun="wish list" disabled={false} onSend={async () => {}} {...props} />) })

beforeEach(() => list.mockResolvedValue({ friends: [friend('k', 'Kate'), friend('l', 'Leo'), friend('n', 'Someone', false)], links: [] }))

it('offers the friends who weren’t told yet, and says who was', async () => {
  const onSend = jest.fn().mockResolvedValue(undefined)
  await show({ onSend, sentTo: [{ id: 'l', name: 'Leo', avatar: null }] })
  expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['Send to Kate'])
  expect(screen.getByText('Sent to Leo.')).toBeInTheDocument()
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Send to Kate' })))
  expect(onSend).toHaveBeenCalledWith('k')
})

it.each([
  ['not_a_friend', 'You aren’t friends with them any more.'],
  ['page_closed', 'This wish list can’t be opened right now, so it was not sent.'],
  ['display_name_required', 'Fill in your name in your profile first, so they know who sent it.'],
  ['other', 'That was not sent. Try again.'],
])('says why it was not sent: %s', async (code, text) => {
  await show({ onSend: jest.fn().mockRejectedValue(new ApiError(409, code, code)) })
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Send to Kate' })))
  expect(screen.getByRole('alert')).toHaveTextContent(text)
})

it('is not there without friends, or when they can’t be loaded', async () => {
  list.mockRejectedValue(new Error('offline'))
  await show()
  expect(screen.queryByRole('button')).toBeNull()
  expect(screen.queryByText(/Send it/)).toBeNull()
})

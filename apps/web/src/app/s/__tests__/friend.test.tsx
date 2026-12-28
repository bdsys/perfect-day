import { act, fireEvent, render, screen } from '@testing-library/react'
import FriendLanding from '../[token]/FriendLanding'
import { api, ApiError } from '@/lib/api'

const mockReplace = jest.fn()
jest.mock('next/navigation', () => {
  const router = { replace: (to: string) => mockReplace(to) }
  return { useRouter: () => router }
})
let mockAuth: { user: unknown; loading: boolean; refreshUser: () => Promise<void> }
jest.mock('@/lib/auth-context', () => ({ useAuth: () => mockAuth }))
jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: { auth: { updateProfile: jest.fn() }, friends: { look: jest.fn(), accept: jest.fn() } },
}))

const f = api.friends as unknown as Record<string, jest.Mock>
const person = { id: 'k', name: 'Kate', avatar: { kind: 'photo' } }
const fail = (status: number, code: string) => new ApiError(status, code, code)

beforeEach(() => {
  jest.clearAllMocks()
  mockAuth = { user: { id: 'u1' }, loading: false, refreshUser: jest.fn().mockResolvedValue(undefined) }
  f.look.mockResolvedValue({ person, state: 'open', picture: 'data:image/jpeg;base64,AAAA' })
  f.accept.mockResolvedValue({ person })
})

const show = async () => {
  const shown = render(<FriendLanding token="friend-tok" />)
  await act(async () => {})
  return shown
}
const click = async (name: string) => {
  await act(async () => { fireEvent.click(screen.getByRole('button', { name })) })
}

it('signed out: asks to sign in, and says nobody’s name', async () => {
  mockAuth.user = null
  await show()
  expect(screen.getByText(/Somebody wants to add you on Perfect Day\./)).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/login?next=%2Fs%2Ffriend-tok')
  expect(screen.getByRole('link', { name: 'Create an account' })).toHaveAttribute('href', '/register?next=%2Fs%2Ffriend-tok')
  expect(f.look).not.toHaveBeenCalled()
})

it('shows who it is and what being friends means, and accepts nothing by itself', async () => {
  const { container } = await show()
  expect(screen.getByText('Kate wants to add you on Perfect Day.')).toBeInTheDocument()
  expect(screen.getByText('You each see the other’s name and picture, nothing else.')).toBeInTheDocument()
  expect(container.querySelector('img')).toHaveAttribute('src', 'data:image/jpeg;base64,AAAA')
  expect(f.accept).not.toHaveBeenCalled()
})

it('Accept makes you friends', async () => {
  await show()
  await click('Accept')
  expect(f.accept).toHaveBeenCalledWith('friend-tok')
  expect(screen.getByText('You and Kate are friends now.')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Friends and family' })).toHaveAttribute('href', '/profile/friends')
})

it('Not now leaves without accepting', async () => {
  await show()
  await click('Not now')
  expect(f.accept).not.toHaveBeenCalled()
  expect(mockReplace).toHaveBeenCalledWith('/')
})

it('asks for your name when you have none, then accepts', async () => {
  f.accept.mockRejectedValueOnce(fail(409, 'display_name_required'))
  ;(api.auth.updateProfile as jest.Mock).mockResolvedValue({})
  await show()
  await click('Accept')
  fireEvent.change(screen.getByLabelText('Your name, as Kate will see it'), { target: { value: 'Nan' } })
  await click('Save and accept')
  expect(api.auth.updateProfile).toHaveBeenCalledWith({ display_name: 'Nan' })
  expect(screen.getByText('You and Kate are friends now.')).toBeInTheDocument()
})

it('your own link says who it is for', async () => {
  f.look.mockResolvedValue({ person, state: 'own', picture: null })
  await show()
  expect(screen.getByText('This is your link. Send it to the person you want to add.')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Accept' })).toBeNull()
})

it('already friends says so', async () => {
  f.look.mockResolvedValue({ person, state: 'friends', picture: null })
  await show()
  expect(screen.getByText('You and Kate are already friends.')).toBeInTheDocument()
})

it.each([
  ['link_inactive', 404, 'This link isn’t working any more. Ask for a new one.'],
  ['x', 503, 'Something went wrong. Please try again.'],
])('looking fails with %s', async (code, status, words) => {
  f.look.mockRejectedValue(fail(status, code))
  await show()
  expect(screen.getByText(words)).toBeInTheDocument()
})

it.each([
  ['link_inactive', 404, 'This link isn’t working any more. Ask for a new one.'],
  ['too_many_friends', 409, 'One of you has 200 friends, which is the most there can be.'],
])('accepting fails with %s', async (code, status, words) => {
  f.accept.mockRejectedValue(fail(status, code))
  await show()
  await click('Accept')
  expect(screen.getByRole('alert')).toHaveTextContent(words)
})

import { render, screen, waitFor } from '@testing-library/react'
import { api, type Person } from '@/lib/api'
import { PeoplePictures, PersonAvatar } from '@/components/PersonAvatar'

jest.mock('@/lib/api', () => ({ api: { people: { avatar: jest.fn() } } }))
const avatar = api.people.avatar as jest.Mock

const sam: Person = { id: 'p1', name: 'Sam', avatar: { kind: 'photo' } }
const img = () => document.querySelector('img')

beforeEach(() => {
  avatar.mockReset().mockResolvedValue(new Blob(['x']))
  ;(URL.createObjectURL as jest.Mock) = jest.fn(() => 'blob:sam')
  ;(URL.revokeObjectURL as jest.Mock) = jest.fn()
})

it('shows the picture, asking once however often the person appears', async () => {
  const { unmount } = render(
    <PeoplePictures>
      <PersonAvatar person={sam} size={32} />
      <PersonAvatar person={sam} size={32} />
    </PeoplePictures>,
  )
  await waitFor(() => expect(document.querySelectorAll('img')).toHaveLength(2))
  expect(avatar).toHaveBeenCalledTimes(1)
  expect(avatar).toHaveBeenCalledWith('p1')
  unmount()
  await waitFor(() => expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:sam'))
})

it('shows the first letter of the name when the picture cannot be loaded', async () => {
  avatar.mockRejectedValue(new Error('404'))
  render(<PeoplePictures><PersonAvatar person={sam} size={32} /></PeoplePictures>)
  await waitFor(() => expect(avatar).toHaveBeenCalled())
  expect(screen.getByText('S')).toBeInTheDocument()
  expect(img()).toBeNull()
})

it('asks for nothing when the person has no picture', () => {
  render(
    <PeoplePictures>
      <PersonAvatar person={{ ...sam, avatar: { kind: 'initial' } }} size={32} />
    </PeoplePictures>,
  )
  expect(screen.getByText('S')).toBeInTheDocument()
  expect(avatar).not.toHaveBeenCalled()
})

import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import SendPhotos from '../SendPhotos'
import { api, ApiError } from '@/lib/api'

jest.mock('../PhotoThumbnail', () => ({
  PhotoThumbnail: ({ photoId }: { photoId: string }) => <span>thumb {photoId}</span>,
}))
jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return { ...actual, api: { photoShares: { list: jest.fn(), create: jest.fn(), turnOff: jest.fn() } } }
})

const list = api.photoShares.list as jest.Mock
const create = api.photoShares.create as jest.Mock
const turnOff = api.photoShares.turnOff as jest.Mock

const share = (over = {}) => ({
  id: 's1', url_token: 'tok', photo_count: 2, expires_at: '2026-12-11T10:00:00Z',
  state: 'open', opened_by_name: null, opened_at: null, ...over,
})
const ids = (n: number) => Array.from({ length: n }, (_, i) => `p${i + 1}`)

beforeEach(() => {
  jest.clearAllMocks()
  list.mockResolvedValue([])
  jest.spyOn(window, 'confirm').mockReturnValue(true)
})

describe('SendPhotos', () => {
  it('more_than_twenty_cannot_be_ticked', async () => {
    render(<SendPhotos entryId="e1" photoIds={ids(22)} readOnly={false} plan={null} />)
    fireEvent.click(screen.getByRole('button', { name: 'Send photos' }))
    const boxes = await screen.findAllByRole('checkbox')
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
    fireEvent.click(screen.getByRole('button', { name: 'Send photos' }))
    fireEvent.click(screen.getByRole('button', { name: 'Make link' }))
    await waitFor(() => expect(create).toHaveBeenCalledWith('e1', ['p1', 'p2']))
    expect(await screen.findByDisplayValue(`${window.location.origin}/s/tok`)).toBeInTheDocument()
    expect(screen.getByText('For one person. Whoever opens it first gets the photos.')).toBeInTheDocument()
  })

  it('nothing_ticked_cannot_make_a_link', async () => {
    render(<SendPhotos entryId="e1" photoIds={ids(1)} readOnly={false} plan={null} />)
    fireEvent.click(screen.getByRole('button', { name: 'Send photos' }))
    fireEvent.click(screen.getByRole('checkbox'))
    expect(screen.getByRole('button', { name: 'Make link' })).toBeDisabled()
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
    render(<SendPhotos entryId="e1" photoIds={ids(2)} readOnly={false} plan={null} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Turn off' }))
    await waitFor(() => expect(turnOff).toHaveBeenCalledWith('s1'))
    expect(await screen.findByText('Turned off')).toBeInTheDocument()
  })

  it('the_plan_limit_is_said_plainly', async () => {
    create.mockRejectedValue(new ApiError(403, 'tier_limit', 'tier_limit', { source: 'photo_share', limit: 3 }))
    render(<SendPhotos entryId="e1" photoIds={ids(1)} readOnly={false} plan={null} />)
    fireEvent.click(screen.getByRole('button', { name: 'Send photos' }))
    fireEvent.click(screen.getByRole('button', { name: 'Make link' }))
    expect(await screen.findByText(
      'Your plan keeps 3 unopened photo links at a time. Turn one off, or wait for one to be opened.',
    )).toBeInTheDocument()
  })
})

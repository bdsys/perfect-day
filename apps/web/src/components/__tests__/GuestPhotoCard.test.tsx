import { render, screen } from '@testing-library/react'
import GuestPhotoCard from '../GuestPhotoCard'
import { api } from '@/lib/api'

jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return { ...actual, api: { entries: { list: jest.fn() }, guestPhotos: { image: jest.fn(), add: jest.fn(), remove: jest.fn() } } }
})

const GP = {
  kind: 'guest' as const, diary_id: 'd',
  id: 'g1', sender_name: 'Aunt Jo', source_kind: 'party' as const, source_title: 'Pool party', source_day: null,
  taken_at: null, suggested_date: '2026-03-14', created_at: '2026-03-15T01:00:00Z', delete_after: '2026-04-14',
}

describe('GuestPhotoCard', () => {
  it('shows a placeholder when the thumbnail fails, and disables Add on a read-only diary', async () => {
    ;(api.guestPhotos.image as jest.Mock).mockRejectedValue(new Error('x'))
    render(<GuestPhotoCard photo={GP} diary={{ id: 'd', name: 'Emma', read_only: true, plan_name: 'Free' }} onGone={jest.fn()} onAdded={jest.fn()} />)
    expect(await screen.findByText("Couldn't load this photo.")).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Add to diary' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Delete' })).toBeEnabled()
  })
})

import { render, screen } from '@testing-library/react'
import ComingUp from '../ComingUp'
import { api } from '@/lib/api'

jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return { ...actual, api: { wishLists: { comingUp: jest.fn() } } }
})

const party = (id: string, title: string, party_date: string, cancelled = false) => ({
  id, diary_id: 'diary-1', title, party_date, start_time: '14:00:00', status: 'published', cancelled,
})

const row = (id: string, title: string, list_date: string) => ({
  id, diary_id: 'diary-1', title, list_date, status: 'published', item_count: 1,
})

beforeEach(() => jest.resetAllMocks())

describe('ComingUp', () => {
  it('Coming up lists soonest first and is hidden when empty', async () => {
    ;(api.wishLists.comingUp as jest.Mock).mockResolvedValueOnce({
      wish_lists: [row('b', 'Christmas', '2026-12-25'), row('a', "Emma's 6th birthday", '2026-03-14')],
      parties: [],
    })
    const { container, unmount } = render(<ComingUp diaryId="diary-1" />)
    const links = await screen.findAllByRole('link')
    expect(links.map((l) => l.textContent)).toEqual([
      "Wish list · Emma's 6th birthday · Sat 14 Mar",
      'Wish list · Christmas · Fri 25 Dec',
    ])
    expect(links[0]).toHaveAttribute('href', '/diaries/diary-1/wish-lists/a')
    unmount()

    ;(api.wishLists.comingUp as jest.Mock).mockResolvedValueOnce({ wish_lists: [], parties: [] })
    const empty = render(<ComingUp diaryId="diary-1" />)
    await new Promise((r) => setTimeout(r))
    expect(api.wishLists.comingUp).toHaveBeenCalledTimes(2)
    expect(empty.container).toBeEmptyDOMElement()
    expect(container).toBeEmptyDOMElement()
  })

  it('merges invitations and wish lists by date, and marks a cancelled one', async () => {
    ;(api.wishLists.comingUp as jest.Mock).mockResolvedValueOnce({
      wish_lists: [row('w', 'Christmas', '2026-12-25'), row('w2', 'Birthday list', '2026-03-14')],
      parties: [party('p1', 'Pool party', '2026-03-10'), party('p2', 'Tea party', '2026-12-20', true)],
    })
    render(<ComingUp diaryId="diary-1" />)
    const links = await screen.findAllByRole('link')
    expect(links.map((l) => l.textContent)).toEqual([
      'Invitation · Pool party · Tue 10 Mar',
      'Wish list · Birthday list · Sat 14 Mar',
      'Invitation · Tea party · Sun 20 Dec · Cancelled',
      'Wish list · Christmas · Fri 25 Dec',
    ])
    expect(links[0]).toHaveAttribute('href', '/diaries/diary-1/invitations/p1')
  })

  it('stays hidden when the lookup fails', async () => {
    ;(api.wishLists.comingUp as jest.Mock).mockRejectedValue(new Error('boom'))
    const { container } = render(<ComingUp diaryId="diary-1" />)
    await new Promise((r) => setTimeout(r))
    expect(container).toBeEmptyDOMElement()
  })
})

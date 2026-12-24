import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { api } from '@/lib/api'
import { FeedPhotos } from '@/components/FeedPhotos'

jest.mock('@/lib/api', () => ({ api: { photos: { get: jest.fn(), copy: jest.fn() } } }))
const get = api.photos.get as jest.Mock

let observers: { cb: (e: { isIntersecting: boolean }[]) => void; options?: { rootMargin?: string } }[]
const comeNear = () => act(() => observers.forEach((o) => o.cb([{ isIntersecting: true }])))

beforeEach(() => {
  observers = []
  get.mockReset().mockResolvedValue(new Blob(['x']))
  global.IntersectionObserver = jest.fn((cb, options) => {
    observers.push({ cb, options })
    return { observe: jest.fn(), disconnect: jest.fn() }
  }) as unknown as typeof IntersectionObserver
})

it('loads nothing until the card is near the screen, then only the first photo', async () => {
  render(<FeedPhotos photoIds={['a', 'b', 'c']} label="Swings" />)
  expect(get).not.toHaveBeenCalled()
  expect(observers[0].options?.rootMargin).toBe('400px')
  comeNear()
  await waitFor(() => expect(get).toHaveBeenCalledTimes(1))
  expect(get).toHaveBeenCalledWith('a', 'screen')
  expect(screen.getByText('1 of 3')).toBeInTheDocument()
})

it('starting to swipe loads the next photo, and the count follows', async () => {
  render(<FeedPhotos photoIds={['a', 'b', 'c']} label="Swings" />)
  comeNear()
  const strip = screen.getByTestId('feed-strip')
  Object.defineProperty(strip, 'clientWidth', { value: 300 })
  strip.scrollLeft = 10
  fireEvent.scroll(strip)
  await waitFor(() => expect(get).toHaveBeenCalledWith('b', 'screen'))
  expect(get).not.toHaveBeenCalledWith('c', 'screen')
  expect(screen.getByText('1 of 3')).toBeInTheDocument()
  strip.scrollLeft = 300
  fireEvent.scroll(strip)
  expect(screen.getByText('2 of 3')).toBeInTheDocument()
})

it('tapping a photo opens it large', async () => {
  render(<FeedPhotos photoIds={['a', 'b']} label="Swings" />)
  comeNear()
  fireEvent.click(screen.getByRole('button', { name: 'Swings, photo 2 of 2' }))
  expect(screen.getByRole('dialog', { name: 'Photo' })).toBeInTheDocument()
  await waitFor(() => expect(get).toHaveBeenCalledWith('b', 'full'))
})

it('one photo has no count', () => {
  render(<FeedPhotos photoIds={['a']} label="Swings" />)
  expect(screen.queryByText('1 of 1')).toBeNull()
})

it('a photo that fails leaves an empty box', async () => {
  get.mockRejectedValue(new Error('gone'))
  render(<FeedPhotos photoIds={['a']} label="Swings" />)
  comeNear()
  await waitFor(() => expect(get).toHaveBeenCalled())
  expect(screen.getByRole('button', { name: 'Swings, photo 1 of 1' })).toBeEmptyDOMElement()
})

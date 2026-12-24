import { renderHook, act } from '@testing-library/react'
import { usePhotoBlob } from '../usePhotoBlob'
import { api } from '../api'
import { MAX_PARALLEL_THUMBS } from '../thumbTurns'

jest.mock('../api')
const get = api.photos.get as jest.Mock

function deferred() {
  let resolve!: (b: Blob) => void
  let reject!: (e: unknown) => void
  const promise = new Promise<Blob>((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}
const blob = () => new Blob([new Uint8Array([0xff])], { type: 'image/jpeg' })

let n = 0
beforeEach(() => {
  n = 0
  get.mockReset()
  jest.spyOn(URL, 'createObjectURL').mockClear().mockImplementation(() => `blob:${++n}`)
  jest.spyOn(URL, 'revokeObjectURL').mockClear().mockImplementation(() => {})
})

it('is empty while loading, then gives the object URL', async () => {
  const a = deferred()
  get.mockReturnValueOnce(a.promise)
  const { result } = renderHook(() => usePhotoBlob('a', 'thumb'))
  expect(result.current).toEqual({ src: null, error: false })
  expect(get).toHaveBeenCalledWith('a', 'thumb')
  await act(async () => { a.resolve(blob()) })
  expect(result.current).toEqual({ src: 'blob:1', error: false })
})

it("never shows the previous photo's URL after the photo changes, and revokes it", async () => {
  const a = deferred()
  const b = deferred()
  get.mockReturnValueOnce(a.promise).mockReturnValueOnce(b.promise)
  const { result, rerender } = renderHook(({ id }) => usePhotoBlob(id, 'full'), { initialProps: { id: 'a' } })
  await act(async () => { a.resolve(blob()) })
  rerender({ id: 'b' })
  expect(result.current).toEqual({ src: null, error: false })
  expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:1')
  await act(async () => { b.resolve(blob()) })
  expect(result.current).toEqual({ src: 'blob:2', error: false })
})

it('an error clears as soon as the photo changes', async () => {
  const a = deferred()
  const b = deferred()
  get.mockReturnValueOnce(a.promise).mockReturnValueOnce(b.promise)
  const { result, rerender } = renderHook(({ id }) => usePhotoBlob(id, 'full'), { initialProps: { id: 'a' } })
  await act(async () => { a.reject(new Error('nope')) })
  expect(result.current).toEqual({ src: null, error: true })
  rerender({ id: 'b' })
  expect(result.current).toEqual({ src: null, error: false })
})

it('a late answer for an earlier photo is ignored', async () => {
  const a = deferred()
  const b = deferred()
  get.mockReturnValueOnce(a.promise).mockReturnValueOnce(b.promise)
  const { result, rerender } = renderHook(({ id }) => usePhotoBlob(id, 'full'), { initialProps: { id: 'a' } })
  rerender({ id: 'b' })
  await act(async () => { a.resolve(blob()) })
  expect(result.current).toEqual({ src: null, error: false })
  expect(URL.createObjectURL).not.toHaveBeenCalled()
  await act(async () => { b.resolve(blob()) })
  expect(result.current.src).toBe('blob:1')
})

it('revokes the URL on unmount', async () => {
  const a = deferred()
  get.mockReturnValueOnce(a.promise)
  const { unmount } = renderHook(() => usePhotoBlob('a', 'thumb'))
  await act(async () => { a.resolve(blob()) })
  unmount()
  expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:1')
})

it('asks for nothing until it is wanted, and a picture already here stays when it no longer is', async () => {
  const a = deferred()
  get.mockReturnValueOnce(a.promise)
  const { result, rerender } = renderHook(({ wanted }) => usePhotoBlob('a', 'thumb', wanted), { initialProps: { wanted: false } })
  expect(get).not.toHaveBeenCalled()
  rerender({ wanted: true })
  await act(async () => { a.resolve(blob()) })
  expect(result.current.src).toBe('blob:1')
  rerender({ wanted: false })
  expect(result.current.src).toBe('blob:1')
  expect(URL.revokeObjectURL).not.toHaveBeenCalled()
  expect(get).toHaveBeenCalledTimes(1)
})

it('shown again, a photo is asked for again: the server decides each time who may see it', async () => {
  get.mockResolvedValueOnce(blob()).mockRejectedValueOnce(new Error('not_found'))
  const first = renderHook(() => usePhotoBlob('a', 'thumb'))
  await act(async () => {})
  expect(first.result.current.src).toBe('blob:1')
  first.unmount()
  const again = renderHook(() => usePhotoBlob('a', 'thumb'))
  await act(async () => {})
  expect(again.result.current).toEqual({ src: null, error: true })
})

it('a big picture never waits behind thumbnails, and leaving the page drops the ones waiting', async () => {
  const open: ReturnType<typeof deferred>[] = []
  get.mockImplementation(() => { const d = deferred(); open.push(d); return d.promise })
  const thumbs = Array.from({ length: MAX_PARALLEL_THUMBS + 4 }, (_, i) => renderHook(() => usePhotoBlob(`t${i}`, 'thumb')))
  expect(get).toHaveBeenCalledTimes(MAX_PARALLEL_THUMBS)
  renderHook(() => usePhotoBlob('big', 'full'))
  expect(get).toHaveBeenLastCalledWith('big', 'full')
  thumbs.forEach((t) => t.unmount())
  await act(async () => { open.forEach((d) => d.resolve(blob())) })
  expect(get).toHaveBeenCalledTimes(MAX_PARALLEL_THUMBS + 1)
})

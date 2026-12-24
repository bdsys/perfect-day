import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { api } from '@/lib/api'
import { PhotoLightbox } from '@/components/PhotoLightbox'
import { SavePhotoButton } from '@/components/SavePhotoButton'

jest.mock('@/lib/api', () => ({ api: { photos: { get: jest.fn(), copy: jest.fn() } } }))
const copy = api.photos.copy as jest.Mock

const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1'
const IPAD = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15'
const ANDROID = 'Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 Chrome/143.0 Mobile Safari/537.36'

const share = jest.fn()
let downloads: { name: string; href: string }[]

function device(userAgent: string, { touch = 5, canShare = true } = {}) {
  const set = (k: string, value: unknown) => Object.defineProperty(navigator, k, { value, configurable: true })
  set('userAgent', userAgent)
  set('maxTouchPoints', touch)
  set('share', share)
  set('canShare', () => canShare)
}
const failure = (name: string) => Object.assign(new Error(name), { name })
const tapSave = () => fireEvent.click(screen.getByRole('button', { name: 'Save' }))
const idle = () => waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled())

beforeEach(() => {
  downloads = []
  share.mockReset().mockResolvedValue(undefined)
  copy.mockReset().mockResolvedValue(new Blob(['x'], { type: 'image/jpeg' }))
  ;(api.photos.get as jest.Mock).mockReset().mockResolvedValue(new Blob(['x']))
  URL.createObjectURL = jest.fn(() => 'blob:saved')
  URL.revokeObjectURL = jest.fn()
  jest.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    downloads.push({ name: this.download, href: this.href })
  })
})
afterEach(() => {
  jest.restoreAllMocks()
  // Own properties set by device(): the real ones are on the prototype.
  for (const k of ['userAgent', 'maxTouchPoints', 'share', 'canShare']) Reflect.deleteProperty(navigator, k)
})

it.each([
  ['an iPhone', IPHONE, 5],
  ['an iPad', IPAD, 5],
])('on %s it opens the share sheet with the file alone', async (_, ua, touch) => {
  device(ua, { touch })
  render(<SavePhotoButton photoId="p1" day="2026-12-20" />)
  tapSave()
  await waitFor(() => expect(share).toHaveBeenCalledTimes(1))
  expect(copy).toHaveBeenCalledWith('p1')
  const data = share.mock.calls[0][0]
  expect(Object.keys(data)).toEqual(['files']) // text or a title can take "Save Image" away
  expect(data.files[0].name).toBe('photo-2026-12-20.jpg')
  expect(data.files[0].type).toBe('image/jpeg')
  expect(downloads).toEqual([])
})

it.each([
  ['an Android phone', ANDROID, 5, true],
  ['a Mac', IPAD, 0, true],
  ['an iPhone that cannot share files', IPHONE, 5, false],
])('on %s it downloads', async (_, ua, touch, canShare) => {
  device(ua, { touch, canShare })
  render(<SavePhotoButton photoId="p1" day="2026-12-20" />)
  tapSave()
  await waitFor(() => expect(downloads).toEqual([{ name: 'photo-2026-12-20.jpg', href: 'blob:saved' }]))
  expect(share).not.toHaveBeenCalled()
})

it('names the file after its type, and has a name without a day', async () => {
  device(ANDROID)
  copy.mockResolvedValue(new Blob(['x'], { type: 'image/png' }))
  render(<SavePhotoButton photoId="p1" day={null} />)
  tapSave()
  await waitFor(() => expect(downloads[0]?.name).toBe('photo.png'))
})

it('an iPhone that took too long asks for one more tap, and does not load it again', async () => {
  device(IPHONE)
  share.mockRejectedValueOnce(failure('NotAllowedError'))
  render(<SavePhotoButton photoId="p1" />)
  tapSave()
  expect(await screen.findByText('Ready. Tap Save again.')).toBeInTheDocument()
  tapSave()
  expect(share).toHaveBeenCalledTimes(2)
  expect(copy).toHaveBeenCalledTimes(1)
  expect(screen.queryByText('Ready. Tap Save again.')).toBeNull()
})

it('a share sheet that will not open at all ends in a download', async () => {
  device(IPHONE)
  share.mockRejectedValue(failure('NotAllowedError'))
  render(<SavePhotoButton photoId="p1" />)
  tapSave()
  await screen.findByText('Ready. Tap Save again.')
  tapSave()
  await waitFor(() => expect(downloads).toHaveLength(1))
})

it('closing the share sheet says nothing', async () => {
  device(IPHONE)
  share.mockRejectedValue(failure('AbortError'))
  render(<SavePhotoButton photoId="p1" />)
  tapSave()
  await waitFor(() => expect(share).toHaveBeenCalled())
  await idle()
  expect(screen.getByRole('status')).toBeEmptyDOMElement()
  expect(downloads).toEqual([])
})

it('works again when iOS never answers after "Save Image"', async () => {
  device(IPHONE)
  share.mockReturnValue(new Promise(() => {}))
  render(<SavePhotoButton photoId="p1" />)
  tapSave()
  await waitFor(() => expect(share).toHaveBeenCalled())
  await idle()
})

it('says so when the photo cannot be fetched', async () => {
  device(ANDROID)
  copy.mockRejectedValue(new Error('gone'))
  render(<SavePhotoButton photoId="p1" />)
  tapSave()
  expect(await screen.findByText("Couldn't save the photo. Try again.")).toBeInTheDocument()
  await idle()
})

describe('in the full-screen view', () => {
  const props = { photoIds: ['a', 'b'], onIndexChange: jest.fn(), onClose: jest.fn() }

  it('saves the photo on screen and does not close the view', async () => {
    device(ANDROID)
    render(<PhotoLightbox {...props} index={1} day="2026-12-20" />)
    expect(copy).not.toHaveBeenCalled() // nothing is made until it is asked for
    tapSave()
    await waitFor(() => expect(downloads[0]?.name).toBe('photo-2026-12-20.jpg'))
    expect(copy).toHaveBeenCalledWith('b')
    expect(props.onClose).not.toHaveBeenCalled()
  })

  it('moving on while a photo is being fetched saves nothing', async () => {
    device(IPHONE)
    let arrive: (b: Blob) => void = () => {}
    copy.mockReturnValueOnce(new Promise((r) => { arrive = r }))
    const { rerender } = render(<PhotoLightbox {...props} index={0} />)
    tapSave()
    rerender(<PhotoLightbox {...props} index={1} />)
    await act(async () => arrive(new Blob(['x'], { type: 'image/jpeg' })))
    expect(share).not.toHaveBeenCalled()
    expect(downloads).toEqual([])
    expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled()
  })
})

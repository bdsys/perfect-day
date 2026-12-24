import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { PhoneNoticesInvite, PhoneNoticesSwitch } from '../PhoneNotices'
import { deviceWord, pushStatus, pushSupport, turnOff, turnOn } from '@/lib/push'

const mockUser = { id: 'u1' }
jest.mock('@/lib/auth-context', () => ({ useAuth: () => ({ user: mockUser }) }))
jest.mock('@/lib/push', () => ({
  deviceWord: jest.fn(), pushStatus: jest.fn(), pushSupport: jest.fn(), turnOn: jest.fn(), turnOff: jest.fn(),
}))
const status = pushStatus as jest.Mock
const support = pushSupport as jest.Mock
const on = turnOn as jest.Mock
const off = turnOff as jest.Mock

const is = (state: string) => status.mockResolvedValue({ state, publicKey: 'K' })
/** Lets an answer that changes nothing arrive. */
const settled = () => waitFor(() => expect(status).toHaveBeenCalled())

beforeEach(() => {
  localStorage.clear()
  jest.clearAllMocks()
  ;(deviceWord as jest.Mock).mockReturnValue('phone')
  support.mockReturnValue('ok')
  is('off')
})

describe('the invitation on the Feed', () => {
  const heading = { name: 'Get a notice on this phone when there’s a new entry' }

  it('turns it on from a tap, and says where to turn it off', async () => {
    on.mockResolvedValue('on')
    render(<PhoneNoticesInvite />)
    expect(await screen.findByRole('heading', heading)).toBeInTheDocument()
    expect(on).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Turn on' }))
    expect(on).toHaveBeenCalledWith('u1', 'K')
    expect(await screen.findByRole('status')).toHaveTextContent('turn it off in Profile')
  })

  it('Not now is for good', async () => {
    const { unmount } = render(<PhoneNoticesInvite />)
    fireEvent.click(await screen.findByRole('button', { name: 'Not now' }))
    expect(screen.queryByRole('heading')).toBeNull()
    unmount()
    status.mockClear()
    render(<PhoneNoticesInvite />)
    expect(status).not.toHaveBeenCalled()
  })

  it('gives an iPhone the steps instead of a button', async () => {
    support.mockReturnValue('home-screen')
    is('home-screen')
    render(<PhoneNoticesInvite />)
    expect(await screen.findByText(/Add to Home Screen, then Add/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Turn on' })).toBeNull()
  })

  it.each(['hidden', 'on', 'blocked'])('is not there when it is %s', async (state) => {
    is(state)
    const { container } = render(<PhoneNoticesInvite />)
    await settled()
    expect(container).toBeEmptyDOMElement()
  })

  it('doesn’t ask the server in a browser that can’t', () => {
    support.mockReturnValue('unsupported')
    const { container } = render(<PhoneNoticesInvite />)
    expect(status).not.toHaveBeenCalled()
    expect(container).toBeEmptyDOMElement()
  })

  it('explains a no to the browser’s question, and a failure can be tried again', async () => {
    on.mockRejectedValueOnce(new Error('x')).mockResolvedValueOnce('blocked')
    render(<PhoneNoticesInvite />)
    fireEvent.click(await screen.findByRole('button', { name: 'Turn on' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Try again')
    fireEvent.click(screen.getByRole('button', { name: 'Turn on' }))
    expect(await screen.findByRole('status')).toHaveTextContent('set to block notices')
  })
})

describe('the switch in Profile', () => {
  const find = () => screen.findByRole('switch', { name: 'New entries, on this phone' })

  it('turns on and off', async () => {
    on.mockResolvedValue('on')
    off.mockResolvedValue(undefined)
    render(<PhoneNoticesSwitch />)
    expect(await find()).not.toBeChecked()
    fireEvent.click(await find())
    await waitFor(() => expect(screen.getByRole('switch')).toBeChecked())
    await waitFor(() => expect(screen.getByRole('switch')).toBeEnabled())
    fireEvent.click(screen.getByRole('switch'))
    await waitFor(() => expect(screen.getByRole('switch')).not.toBeChecked())
    expect(off).toHaveBeenCalled()
  })

  it.each([
    ['blocked', /set to block notices/],
    ['unsupported', /can’t show notices/],
    ['home-screen', /on your Home Screen:/],
  ])('%s: can’t be switched, and says why', async (state, why) => {
    is(state)
    render(<PhoneNoticesSwitch />)
    expect(await find()).toBeDisabled()
    expect(screen.getByText(why)).toBeInTheDocument()
  })

  it('is not there without a key, or when the server doesn’t answer', async () => {
    is('hidden')
    const { container, unmount } = render(<PhoneNoticesSwitch />)
    await settled()
    expect(container).toBeEmptyDOMElement()
    unmount()
    status.mockClear().mockRejectedValue(new Error('offline'))
    const second = render(<PhoneNoticesSwitch />)
    await settled()
    expect(second.container).toBeEmptyDOMElement()
  })
})

import { useState } from 'react'
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react'
import { PhotoImportNotice } from '../PhotoImportNotice'
import { api, ApiError, type PhotoImport } from '../../lib/api'
import { GooglePhotosPick } from '../GooglePhotosPick'
import { navigateTo } from '../../lib/navigate'

jest.mock('../../lib/navigate', () => ({ navigateTo: jest.fn() }))
jest.mock('../../lib/api', () => {
  const actual = jest.requireActual('../../lib/api')
  return {
    ...actual,
    api: {
      photoImports: { listForEntry: jest.fn(), listForLibrary: jest.fn(), dismiss: jest.fn(), cancel: jest.fn(), create: jest.fn() },
      integrations: { getGoogleAuthUrl: jest.fn(), list: jest.fn() },
    },
  }
})

const listForEntry = api.photoImports.listForEntry as jest.Mock
const dismiss = api.photoImports.dismiss as jest.Mock
const authUrl = api.integrations.getGoogleAuthUrl as jest.Mock

function imp(over: Partial<PhotoImport> = {}): PhotoImport {
  return { id: 'i1', entry_id: 'e1', status: 'done', added_count: 0, already_there: 0, skipped_videos: 0, failed_names: [], over_limit: 0, over_storage: 0, ...over }
}

afterEach(() => {
  jest.clearAllMocks()
  jest.useRealTimers()
})

describe('PhotoImportNotice', () => {
  it('notice wording for added, skipped and failed', async () => {
    listForEntry.mockResolvedValue([imp({ added_count: 12, skipped_videos: 2, failed_names: ['IMG_1234.HEIC'] })])
    render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} onDismiss={jest.fn()} />)
    expect(await screen.findByText(
      "12 photos added from Google Photos · 2 videos skipped · 1 couldn't be copied (IMG_1234.HEIC): pick it again from Google Photos",
    )).toBeInTheDocument()
  })

  it('uses singular wording', async () => {
    listForEntry.mockResolvedValue([imp({ added_count: 1, skipped_videos: 1 })])
    render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} onDismiss={jest.fn()} />)
    expect(await screen.findByText('1 photo added from Google Photos · 1 video skipped')).toBeInTheDocument()
  })

  // Row 113: a pick of photos already on the entry is not "none picked".
  it('says the picked photos were already on the entry', async () => {
    listForEntry.mockResolvedValue([imp({ already_there: 2 })])
    render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} onDismiss={jest.fn()} />)
    expect(await screen.findByText('2 photos were already on this entry')).toBeInTheDocument()
    expect(screen.queryByText(/No photos were picked/)).not.toBeInTheDocument()
  })

  it('counts new and already-there photos together, singular', async () => {
    listForEntry.mockResolvedValue([imp({ added_count: 1, already_there: 1 })])
    render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} onDismiss={jest.fn()} />)
    expect(
      await screen.findByText('1 photo added from Google Photos · 1 photo was already on this entry'),
    ).toBeInTheDocument()
  })

  // Row 116: picks the plan's photo limit left out are counted, not "none picked".
  it('says how many the plan limit left out', async () => {
    listForEntry.mockResolvedValue([imp({ added_count: 1, over_limit: 2 })])
    render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} onDismiss={jest.fn()} />)
    expect(
      await screen.findByText('1 photo added from Google Photos · 2 not added (Free plan: 1 photo per entry)'),
    ).toBeInTheDocument()
  })

  it('a full entry is not "none picked"', async () => {
    listForEntry.mockResolvedValue([imp({ over_limit: 1 })])
    render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} onDismiss={jest.fn()} />)
    expect(await screen.findByText('1 photo not added (Free plan: 1 photo per entry)')).toBeInTheDocument()
    expect(screen.queryByText(/No photos were picked/)).not.toBeInTheDocument()
  })

  it('says how many the photo storage left out', async () => {
    listForEntry.mockResolvedValue([imp({ added_count: 3, over_storage: 2 })])
    render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} onDismiss={jest.fn()} />)
    expect(
      await screen.findByText('3 photos added from Google Photos · 2 not added (photo storage is full)'),
    ).toBeInTheDocument()
  })

  it('orders already-there, not added, then videos', async () => {
    listForEntry.mockResolvedValue([imp({ already_there: 1, over_limit: 1, skipped_videos: 1 })])
    render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} onDismiss={jest.fn()} />)
    expect(
      await screen.findByText(
        '1 photo was already on this entry · 1 not added (Free plan: 1 photo per entry) · 1 video skipped',
      ),
    ).toBeInTheDocument()
  })

  it('still says no photos were picked when nothing was chosen', async () => {
    listForEntry.mockResolvedValue([imp()])
    render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} onDismiss={jest.fn()} />)
    expect(await screen.findByText('No photos were picked in Google Photos.')).toBeInTheDocument()
  })

  it('needs_reconnect offers reconnect', async () => {
    listForEntry.mockResolvedValue([imp({ status: 'needs_reconnect' })])
    authUrl.mockResolvedValue({ url: 'https://accounts.google.com/y' })
    render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} onDismiss={jest.fn()} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Reconnect Google Photos' }))
    await waitFor(() => expect(navigateTo).toHaveBeenCalledWith('https://accounts.google.com/y'))
    expect(authUrl).toHaveBeenCalledWith('photos', '/entries/e1')
  })

  it('dismiss hides the notice', async () => {
    listForEntry.mockResolvedValue([imp({ added_count: 3 })])
    dismiss.mockResolvedValue(undefined)
    const onDismiss = jest.fn()
    render(<PhotoImportNotice entryId="e1" refreshKey={0} onDismiss={onDismiss} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Dismiss' }))
    await waitFor(() => expect(screen.queryByText(/photos added/)).not.toBeInTheDocument())
    expect(dismiss).toHaveBeenCalledWith('i1')
    expect(onDismiss).toHaveBeenCalled()
  })

  it('on load with a waiting import, shows the waiting line and polls every 3 s', async () => {
    jest.useFakeTimers()
    listForEntry.mockResolvedValue([imp({ status: 'waiting' })])
    render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} />)
    await act(async () => {})
    expect(screen.getByText('Waiting for you to finish in Google Photos…')).toBeInTheDocument()
    expect(listForEntry).toHaveBeenCalledTimes(1)
    await act(async () => { jest.advanceTimersByTime(3000) })
    expect(listForEntry).toHaveBeenCalledTimes(2)
  })

  it('copying shows its own line', async () => {
    listForEntry.mockResolvedValue([imp({ status: 'copying' })])
    render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} />)
    expect(await screen.findByText('Copying photos from Google Photos…')).toBeInTheDocument()
  })

  it('copying offers Cancel, so a stuck copy never traps the entry', async () => {
    listForEntry.mockResolvedValue([imp({ status: 'copying' })])
    ;(api.photoImports.cancel as jest.Mock).mockResolvedValue(undefined)
    render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(api.photoImports.cancel).toHaveBeenCalledWith('i1'))
  })

  it('two quick taps on Reconnect give one authorize call', async () => {
    listForEntry.mockResolvedValue([imp({ status: 'needs_reconnect' })])
    authUrl.mockReturnValue(new Promise(() => {}))
    render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} onDismiss={jest.fn()} />)
    const btn = await screen.findByRole('button', { name: 'Reconnect Google Photos' })
    fireEvent.click(btn)
    fireEvent.click(btn)
    expect(authUrl).toHaveBeenCalledTimes(1)
    expect(btn).toBeDisabled()
  })

  it('cancel on the waiting line calls cancel', async () => {
    listForEntry.mockResolvedValue([imp({ status: 'waiting' })])
    ;(api.photoImports.cancel as jest.Mock).mockResolvedValue(undefined)
    render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(api.photoImports.cancel).toHaveBeenCalledWith('i1'))
  })

  it('while watching for a new pick, polls every 3 s even with nothing in flight', async () => {
    jest.useFakeTimers()
    listForEntry.mockResolvedValue([])
    render(<PhotoImportNotice entryId="e1" watching onFinished={jest.fn()} onDismiss={jest.fn()} />)
    await act(async () => {})
    expect(listForEntry).toHaveBeenCalledTimes(1)
    await act(async () => { jest.advanceTimersByTime(3000) })
    expect(listForEntry).toHaveBeenCalledTimes(2)
  })

  it('without watching and with nothing in flight, it does not poll', async () => {
    jest.useFakeTimers()
    listForEntry.mockResolvedValue([])
    render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} onDismiss={jest.fn()} />)
    await act(async () => {})
    await act(async () => { jest.advanceTimersByTime(9000) })
    expect(listForEntry).toHaveBeenCalledTimes(1)
  })

  it('a new import that is already done refreshes the photos once', async () => {
    jest.useFakeTimers()
    listForEntry
      .mockResolvedValueOnce([imp({ id: 'old', added_count: 1 })])
      .mockResolvedValue([imp({ id: 'old', added_count: 1 }), imp({ id: 'new', added_count: 2 })])
    const onFinished = jest.fn()
    render(<PhotoImportNotice entryId="e1" watching onFinished={onFinished} onDismiss={jest.fn()} />)
    await act(async () => {})
    expect(onFinished).not.toHaveBeenCalled() // what was there on the first load is not news
    await act(async () => { jest.advanceTimersByTime(3000) })
    expect(onFinished).toHaveBeenCalledTimes(1)
    await act(async () => { jest.advanceTimersByTime(3000) })
    expect(onFinished).toHaveBeenCalledTimes(1)
  })

  it('coming back to the tab checks again', async () => {
    listForEntry.mockResolvedValue([])
    render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} onDismiss={jest.fn()} />)
    await waitFor(() => expect(listForEntry).toHaveBeenCalledTimes(1))
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'visible' })
    act(() => { document.dispatchEvent(new Event('visibilitychange')) })
    await waitFor(() => expect(listForEntry).toHaveBeenCalledTimes(2))
  })

  it('polling stops once nothing is in flight, and onFinished fires once', async () => {
    jest.useFakeTimers()
    const onFinished = jest.fn()
    listForEntry
      .mockResolvedValueOnce([imp({ status: 'copying' })])
      .mockResolvedValue([imp({ status: 'done', added_count: 2 })])
    render(<PhotoImportNotice entryId="e1" onFinished={onFinished} />)
    await act(async () => {})
    await act(async () => { jest.advanceTimersByTime(3000) })
    expect(onFinished).toHaveBeenCalledTimes(1)
    expect(screen.getByText('2 photos added from Google Photos')).toBeInTheDocument()
    const calls = listForEntry.mock.calls.length
    await act(async () => { jest.advanceTimersByTime(9000) })
    expect(listForEntry).toHaveBeenCalledTimes(calls)
  })

  it('closing the panel during the wait still ends in the outcome notice and a refresh', async () => {
    jest.useFakeTimers()
    ;(api.integrations.list as jest.Mock).mockResolvedValue([
      { provider: 'google', scopes_granted: [], revoked: false, expires_at: null, google_email: null, google_name: null, photos: true },
    ])
    ;(api.photoImports.create as jest.Mock).mockResolvedValue({ id: 'i1', picker_uri: 'https://p', status: 'waiting' })
    jest.spyOn(window, 'open').mockReturnValue({ location: { href: '' }, close: jest.fn() } as unknown as Window)
    listForEntry
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([imp({ status: 'waiting' })])
      .mockResolvedValue([imp({ status: 'done', added_count: 4 })])
    const onFinished = jest.fn()
    function Page() {
      const [panel, setPanel] = useState(true)
      const [inFlight, setInFlight] = useState(false)
      const [key, setKey] = useState(0)
      return (
        <>
          <button onClick={() => setPanel(false)}>close panel</button>
          {panel && (
            <GooglePhotosPick
              entry={{ id: 'e1', entry_date: '2026-05-16' } as never}
              inFlight={inFlight}
              onStarted={() => setKey((k) => k + 1)}
            />
          )}
          <PhotoImportNotice entryId="e1" refreshKey={key} onFinished={onFinished} onInFlightChange={setInFlight} />
        </>
      )
    }
    render(<Page />)
    await act(async () => {})
    fireEvent.click(screen.getByRole('button', { name: /Search Google Photos/ }))
    await act(async () => {})
    expect(screen.getByText('Waiting for you to finish in Google Photos…')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'close panel' }))
    await act(async () => { jest.advanceTimersByTime(3000) })
    expect(onFinished).toHaveBeenCalledTimes(1)
    expect(screen.getByText('4 photos added from Google Photos')).toBeInTheDocument()
  })

  describe('poll errors (TR-34)', () => {
    const CANT_CHECK = "We can't check on your Google Photos pick right now."

    it('a 404 ends the in-flight state silently and stops polling', async () => {
      jest.useFakeTimers()
      const onInFlightChange = jest.fn()
      listForEntry
        .mockResolvedValueOnce([imp({ status: 'copying' })])
        .mockRejectedValue(new ApiError(404, 'not found', 'not_found'))
      render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} onInFlightChange={onInFlightChange} />)
      await act(async () => {})
      await act(async () => { jest.advanceTimersByTime(3000) })
      expect(onInFlightChange).toHaveBeenLastCalledWith(false, false)
      expect(screen.queryByText(CANT_CHECK)).not.toBeInTheDocument()
      expect(screen.queryByText('Copying photos from Google Photos…')).not.toBeInTheDocument()
      const calls = listForEntry.mock.calls.length
      await act(async () => { jest.advanceTimersByTime(12000) })
      expect(listForEntry).toHaveBeenCalledTimes(calls)
    })

    it('three failures in a row show the message and stop polling', async () => {
      jest.useFakeTimers()
      listForEntry
        .mockResolvedValueOnce([imp({ status: 'waiting' })])
        .mockRejectedValue(new Error('network'))
      render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} />)
      await act(async () => {})
      await act(async () => { jest.advanceTimersByTime(3000) })
      await act(async () => { jest.advanceTimersByTime(3000) })
      expect(screen.queryByText(CANT_CHECK)).not.toBeInTheDocument()
      await act(async () => { jest.advanceTimersByTime(3000) })
      expect(screen.getByText(CANT_CHECK)).toBeInTheDocument()
      const calls = listForEntry.mock.calls.length
      await act(async () => { jest.advanceTimersByTime(12000) })
      expect(listForEntry).toHaveBeenCalledTimes(calls)
    })

    it('giving up tells the page nothing is in flight, so the pick line goes away', async () => {
      jest.useFakeTimers()
      ;(api.integrations.list as jest.Mock).mockResolvedValue([
        { provider: 'google', scopes_granted: [], revoked: false, expires_at: null, google_email: null, google_name: null, photos: true },
      ])
      listForEntry
        .mockResolvedValueOnce([imp({ status: 'copying' })])
        .mockRejectedValue(new Error('network'))
      function Page() {
        const [inFlight, setInFlight] = useState(false)
        const [copying, setCopying] = useState(false)
        return (
          <>
            <GooglePhotosPick entry={{ id: 'e1', entry_date: '2026-05-16' } as never} inFlight={inFlight} copying={copying} onStarted={jest.fn()} />
            <PhotoImportNotice entryId="e1" onInFlightChange={(f, c) => { setInFlight(f); setCopying(c) }} />
          </>
        )
      }
      render(<Page />)
      await act(async () => {})
      expect(screen.getByText('Copying your photos from Google Photos…')).toBeInTheDocument()
      for (let i = 0; i < 3; i++) await act(async () => { jest.advanceTimersByTime(3000) })
      expect(screen.getByText(CANT_CHECK)).toBeInTheDocument()
      expect(screen.queryByText('Copying your photos from Google Photos…')).not.toBeInTheDocument()
      expect(screen.queryByText('Google Photos is open. Finish your pick there.')).not.toBeInTheDocument()
      // The notice's own in-progress lines are replaced by the can't-check message too.
      expect(screen.queryByText('Copying photos from Google Photos…')).not.toBeInTheDocument()
      expect(screen.queryByText('Waiting for you to finish in Google Photos…')).not.toBeInTheDocument()
    })

    it('a success in between resets the count', async () => {
      jest.useFakeTimers()
      const waiting = [imp({ status: 'waiting' })]
      listForEntry
        .mockResolvedValueOnce(waiting)
        .mockRejectedValueOnce(new Error('x'))
        .mockRejectedValueOnce(new Error('x'))
        .mockResolvedValueOnce(waiting)
        .mockRejectedValueOnce(new Error('x'))
        .mockRejectedValueOnce(new Error('x'))
        .mockResolvedValue(waiting)
      render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} />)
      await act(async () => {})
      for (let i = 0; i < 6; i++) await act(async () => { jest.advanceTimersByTime(3000) })
      expect(screen.queryByText(CANT_CHECK)).not.toBeInTheDocument()
      expect(screen.getByText('Waiting for you to finish in Google Photos…')).toBeInTheDocument()
    })
  })

  it('Reconnect works again after Back from Google restores the page from bfcache', async () => {
    listForEntry.mockResolvedValue([imp({ status: 'needs_reconnect' })])
    authUrl.mockResolvedValue({ url: 'https://accounts.google.com/y' })
    render(<PhotoImportNotice entryId="e1" onFinished={jest.fn()} onDismiss={jest.fn()} />)
    const btn = await screen.findByRole('button', { name: 'Reconnect Google Photos' })
    fireEvent.click(btn)
    await waitFor(() => expect(navigateTo).toHaveBeenCalled())
    expect(btn).toBeDisabled()
    act(() => { window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true })) })
    expect(btn).not.toBeDisabled()
    fireEvent.click(btn)
    await waitFor(() => expect(authUrl).toHaveBeenCalledTimes(2))
  })

})

describe('row 61: behaviour kept through the React Compiler lint rules', () => {
  const CANT_CHECK = "We can't check on your Google Photos pick right now."

  it('after giving up, a new pick hides the message at once and checks again', async () => {
    jest.useFakeTimers()
    listForEntry
      .mockResolvedValueOnce([imp({ status: 'waiting' })])
      .mockRejectedValueOnce(new Error('network'))
      .mockRejectedValueOnce(new Error('network'))
      .mockRejectedValueOnce(new Error('network'))
    const { rerender } = render(<PhotoImportNotice entryId="e1" refreshKey={0} onFinished={jest.fn()} />)
    await act(async () => {})
    for (let i = 0; i < 3; i++) await act(async () => { jest.advanceTimersByTime(3000) })
    expect(screen.getByText(CANT_CHECK)).toBeInTheDocument()

    let answer!: (l: PhotoImport[]) => void
    listForEntry.mockReturnValueOnce(new Promise<PhotoImport[]>((res) => { answer = res }))
    const calls = listForEntry.mock.calls.length
    rerender(<PhotoImportNotice entryId="e1" refreshKey={1} onFinished={jest.fn()} />)
    expect(screen.queryByText(CANT_CHECK)).not.toBeInTheDocument()
    expect(listForEntry).toHaveBeenCalledTimes(calls + 1)
    await act(async () => { answer([imp({ id: 'i2', status: 'waiting' })]) })
    expect(screen.queryByText(CANT_CHECK)).not.toBeInTheDocument()
  })

  describe('on the Photos page, with no entry (row 110)', () => {
    const listForLibrary = () => api.photoImports.listForLibrary as jest.Mock

    it("shows the library's imports, never an entry's", async () => {
      listForLibrary().mockResolvedValue([imp({ entry_id: null, added_count: 2 })])
      render(<PhotoImportNotice onFinished={jest.fn()} onDismiss={jest.fn()} />)
      expect(await screen.findByText('2 photos added from Google Photos')).toBeInTheDocument()
      expect(listForEntry).not.toHaveBeenCalled()
    })

    it('Reconnect comes back to /photos', async () => {
      listForLibrary().mockResolvedValue([imp({ entry_id: null, status: 'needs_reconnect' })])
      authUrl.mockResolvedValue({ url: 'https://accounts.google.com/y' })
      render(<PhotoImportNotice onFinished={jest.fn()} onDismiss={jest.fn()} />)
      fireEvent.click(await screen.findByRole('button', { name: 'Reconnect Google Photos' }))
      await waitFor(() => expect(navigateTo).toHaveBeenCalledWith('https://accounts.google.com/y'))
      expect(authUrl).toHaveBeenCalledWith('photos', '/photos')
    })
  })
})

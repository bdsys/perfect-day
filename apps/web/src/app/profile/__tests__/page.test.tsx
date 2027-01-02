import { act, render, screen, waitFor, fireEvent } from '@testing-library/react'
import ProfilePage from '../page'
import { api, ApiError } from '@/lib/api'
import { navigateTo } from '@/lib/navigate'
import { getTheme, setTheme } from '@/lib/theme'

jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api')
  return {
    ...actual,
    api: {
      auth: {
        updateProfile: jest.fn(),
        uploadAvatar: jest.fn(),
        deleteAvatar: jest.fn(),
        keptAvatars: jest.fn(),
        keptAvatar: jest.fn(),
        useKeptAvatar: jest.fn(),
        deleteKeptAvatar: jest.fn(),
        logoutAll: jest.fn(),
        logout: jest.fn(),
        deleteAccount: jest.fn(),
        handoverOptions: jest.fn(),
        myPlan: jest.fn(),
      },
      integrations: { list: jest.fn(), getGoogleAuthUrl: jest.fn(), disconnectGoogle: jest.fn() },
    },
  }
})
jest.mock('@/lib/navigate', () => ({ navigateTo: jest.fn(), replaceLocation: jest.fn() }))

const mockRefreshUser = jest.fn()
const mockRefreshCounts = jest.fn().mockResolvedValue(null)
jest.mock('@/lib/feed-summary', () => ({
  useFeedSummary: () => ({ summary: null, failed: false, pathname: '/profile', refresh: mockRefreshCounts }),
}))
const mockLogout = jest.fn()
let mockUser: Record<string, unknown> | null
let mockLoading = false
jest.mock('@/lib/auth-context', () => ({
  useAuth: () => ({ user: mockUser, loading: mockLoading, avatarUrl: null, refreshUser: mockRefreshUser, logout: mockLogout }),
}))
const mockReplace = jest.fn()
let mockSearch = ''
jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: jest.fn(), replace: mockReplace }),
  useSearchParams: () => new URLSearchParams(mockSearch),
}))

const a = api as unknown as {
  auth: Record<string, jest.Mock>
  integrations: Record<string, jest.Mock>
}

beforeEach(() => {
  jest.clearAllMocks()
  mockSearch = ''
  mockUser = {
    id: 'u1', email: 'pat@example.com', temperature_unit: 'F', avatar: { kind: 'initial' },
  }
  a.auth.myPlan.mockResolvedValue({ plan_name: 'Plus' })
  a.auth.updateProfile.mockResolvedValue({})
  a.auth.uploadAvatar.mockResolvedValue({})
  a.auth.keptAvatars.mockResolvedValue([])
  a.auth.keptAvatar.mockResolvedValue(new Blob(['x'], { type: 'image/jpeg' }))
  a.auth.useKeptAvatar.mockResolvedValue({})
  a.auth.deleteKeptAvatar.mockResolvedValue({})
  let blobN = 0
  jest.spyOn(URL, 'createObjectURL').mockImplementation(() => `blob:${++blobN}`)
  URL.revokeObjectURL = jest.fn()
  a.auth.logoutAll.mockResolvedValue(undefined)
  a.auth.deleteAccount.mockResolvedValue({ deletion_scheduled_for: '2026-11-24T17:04:00Z', handovers: {} })
  a.integrations.list.mockResolvedValue([])
  a.auth.handoverOptions.mockResolvedValue([])
  a.auth.logout.mockResolvedValue(undefined)
  mockLogout.mockResolvedValue(undefined)
})

async function renderPage() {
  render(<ProfilePage />)
  await screen.findByText('Plus')
}

describe('ProfilePage', () => {
  it('lays the page out in the page container so it lines up with the header', async () => {
    const { container } = render(<ProfilePage />)
    await screen.findByText('Plus')
    expect(container.querySelector('.page-container')).toContainElement(screen.getByRole('heading', { name: 'Profile' }))
  })

  it('explains a partial Google grant without naming a button this page lacks', async () => {
    mockSearch = 'google=partial&missing=calendar'
    await renderPage()
    const msg = await screen.findByText(/Calendar access wasn't granted/)
    expect(msg.textContent).not.toMatch(/Connect Google Calendar/)
  })

  it('explains a cancelled Google connection', async () => {
    mockSearch = 'google=cancelled'
    await renderPage()
    expect(await screen.findByText('You cancelled the Google connection. Nothing was changed.')).toBeInTheDocument()
  })

  it('reloads the Google connection after a successful connect', async () => {
    mockSearch = 'google=connected'
    await renderPage()
    expect(await screen.findByText('Google connected.')).toBeInTheDocument()
  })

  it('shows who you are and your plan', async () => {
    await renderPage()
    expect(screen.getByRole('heading', { name: 'Profile' })).toBeInTheDocument()
    expect(screen.getByText(/pat@example\.com/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /plans/i })).toHaveAttribute('href', '/plans')
  })

  it('saves the unit on change', async () => {
    await renderPage()
    fireEvent.click(screen.getByRole('radio', { name: '° C' }))
    await waitFor(() => expect(a.auth.updateProfile).toHaveBeenCalledWith({ temperature_unit: 'C' }))
    await waitFor(() => expect(mockRefreshUser).toHaveBeenCalled())
    expect(screen.getByText('Weather on your entries and in new AI drafts.')).toBeInTheDocument()
  })

  it('saves an icon on click and marks it', async () => {
    await renderPage()
    expect(screen.getAllByRole('button', { pressed: false }).filter((b) => b.hasAttribute('aria-pressed'))).toHaveLength(16)
    const panda = screen.getByRole('button', { name: 'panda' })
    fireEvent.click(panda)
    await waitFor(() => expect(a.auth.updateProfile).toHaveBeenCalledWith({ avatar_icon: 'panda' }))
    await waitFor(() => expect(mockRefreshUser).toHaveBeenCalled())
    await waitFor(() => expect(panda).toHaveAttribute('aria-pressed', 'true'))
  })

  it('Use my initial', async () => {
    await renderPage()
    fireEvent.click(screen.getByRole('button', { name: 'Use my initial' }))
    await waitFor(() => expect(a.auth.updateProfile).toHaveBeenCalledWith({ avatar_icon: null }))
    await waitFor(() => expect(mockRefreshUser).toHaveBeenCalled())
  })

  it('uploads a photo and refreshes', async () => {
    await renderPage()
    const file = new File(['x'], 'me.png', { type: 'image/png' })
    fireEvent.change(screen.getByLabelText('Upload a photo'), { target: { files: [file] } })
    await waitFor(() => expect(a.auth.uploadAvatar).toHaveBeenCalledWith(file))
    await waitFor(() => expect(mockRefreshUser).toHaveBeenCalled())
  })

  it.each([
    [413, 'That photo is too large.'],
    [415, "That file isn't a photo we can use."],
    [500, "Couldn't save your icon. Try again."],
  ])('upload errors say what went wrong (%s)', async (status, message) => {
    a.auth.uploadAvatar.mockRejectedValue(new ApiError(status, 'x'))
    await renderPage()
    fireEvent.change(screen.getByLabelText('Upload a photo'), {
      target: { files: [new File(['x'], 'me.png', { type: 'image/png' })] },
    })
    expect(await screen.findByText(message)).toBeInTheDocument()
  })

  describe('kept pictures (row 94)', () => {
    const KEPT = [
      { id: 'k2', created_at: '2026-12-17T10:00:00Z', in_use: true },
      { id: 'k1', created_at: '2026-12-16T10:00:00Z', in_use: false },
    ]

    it('shows kept pictures, the one in use pressed', async () => {
      a.auth.keptAvatars.mockResolvedValue(KEPT)
      await renderPage()
      const uses = await screen.findAllByRole('button', { name: /^Use picture/ })
      expect(uses).toHaveLength(2)
      expect(uses[0]).toHaveAttribute('aria-pressed', 'true')
      expect(uses[1]).toHaveAttribute('aria-pressed', 'false')
      expect(a.auth.keptAvatar).toHaveBeenCalledWith('k1')
      expect(a.auth.keptAvatar).toHaveBeenCalledWith('k2')
    })

    it('tap a kept picture uses it', async () => {
      a.auth.keptAvatars.mockResolvedValue(KEPT)
      await renderPage()
      const uses = await screen.findAllByRole('button', { name: /^Use picture/ })
      fireEvent.click(uses[1])
      await waitFor(() => expect(a.auth.useKeptAvatar).toHaveBeenCalledWith('k1'))
      await waitFor(() => expect(mockRefreshUser).toHaveBeenCalled())
    })

    it('✕ asks, then deletes, and the list reloads', async () => {
      a.auth.keptAvatars.mockResolvedValue(KEPT)
      const confirmSpy = jest.spyOn(window, 'confirm').mockReturnValue(true)
      await renderPage()
      const dels = await screen.findAllByRole('button', { name: /^Delete picture/ })
      const loadsBefore = a.auth.keptAvatars.mock.calls.length
      fireEvent.click(dels[1])
      expect(confirmSpy).toHaveBeenCalledWith("Delete this picture? It can't be brought back.")
      await waitFor(() => expect(a.auth.deleteKeptAvatar).toHaveBeenCalledWith('k1'))
      await waitFor(() => expect(a.auth.keptAvatars.mock.calls.length).toBeGreaterThan(loadsBefore))
      await waitFor(() => expect(mockRefreshUser).toHaveBeenCalled())
      confirmSpy.mockRestore()
    })

    it('✕ cancelled deletes nothing', async () => {
      a.auth.keptAvatars.mockResolvedValue(KEPT)
      const confirmSpy = jest.spyOn(window, 'confirm').mockReturnValue(false)
      await renderPage()
      const dels = await screen.findAllByRole('button', { name: /^Delete picture/ })
      fireEvent.click(dels[0])
      expect(a.auth.deleteKeptAvatar).not.toHaveBeenCalled()
      confirmSpy.mockRestore()
    })

    it('a failed delete says so', async () => {
      a.auth.keptAvatars.mockResolvedValue(KEPT)
      a.auth.deleteKeptAvatar.mockRejectedValue(new ApiError(503, 'storage_unavailable'))
      const confirmSpy = jest.spyOn(window, 'confirm').mockReturnValue(true)
      await renderPage()
      fireEvent.click((await screen.findAllByRole('button', { name: /^Delete picture/ }))[1])
      expect(await screen.findByText("Couldn't delete that picture. Try again.")).toBeInTheDocument()
      confirmSpy.mockRestore()
    })

    it('sixth upload explains the limit', async () => {
      a.auth.uploadAvatar.mockRejectedValue(new ApiError(409, 'x', 'avatar_limit'))
      await renderPage()
      fireEvent.change(screen.getByLabelText('Upload a photo'), {
        target: { files: [new File(['x'], 'me.png', { type: 'image/png' })] },
      })
      expect(await screen.findByText('You have 5 pictures. Delete one to upload another.')).toBeInTheDocument()
    })

    it('a thumbnail that is gone reloads the list once', async () => {
      a.auth.keptAvatars.mockResolvedValueOnce(KEPT).mockResolvedValue([KEPT[0]])
      a.auth.keptAvatar.mockImplementation((id: string) =>
        id === 'k1' ? Promise.reject(new ApiError(404, 'not_found')) : Promise.resolve(new Blob(['x'])),
      )
      await renderPage()
      await waitFor(() => expect(screen.getAllByRole('button', { name: /^Use picture/ })).toHaveLength(1))
      expect(a.auth.keptAvatars).toHaveBeenCalledTimes(2)
    })

    it('no row when nothing is kept', async () => {
      await renderPage()
      await waitFor(() => expect(a.auth.keptAvatars).toHaveBeenCalled())
      expect(screen.queryByRole('button', { name: /^Use picture/ })).toBeNull()
    })

    it('each picture has a name of its own', async () => {
      a.auth.keptAvatars.mockResolvedValue(KEPT)
      await renderPage()
      expect(await screen.findByRole('button', { name: 'Use picture 1' })).toBeInTheDocument()
      for (const name of ['Delete picture 1', 'Use picture 2', 'Delete picture 2']) {
        expect(screen.getByRole('button', { name })).toBeInTheDocument()
      }
    })

    it('the latest load wins when an older one answers after it', async () => {
      let slow!: (list: typeof KEPT) => void
      a.auth.keptAvatars.mockReturnValueOnce(new Promise((ok) => { slow = ok }))
      await renderPage()
      a.auth.keptAvatars.mockResolvedValue([KEPT[0]])
      fireEvent.click(screen.getByRole('button', { name: 'panda' }))
      await screen.findByRole('button', { name: 'Use picture 1' })
      await act(async () => slow(KEPT))
      expect(screen.getAllByRole('button', { name: /^Use picture/ })).toHaveLength(1)
      expect(URL.createObjectURL).toHaveBeenCalledTimes(1)
      expect(URL.revokeObjectURL).not.toHaveBeenCalled()
    })

    it('a picture that arrives after leaving the page is not kept in memory', async () => {
      let arrive!: (b: Blob) => void
      a.auth.keptAvatars.mockResolvedValue([KEPT[0]])
      a.auth.keptAvatar.mockReturnValue(new Promise((ok) => { arrive = ok }))
      const { unmount } = render(<ProfilePage />)
      await waitFor(() => expect(a.auth.keptAvatar).toHaveBeenCalled())
      unmount()
      await act(async () => arrive(new Blob(['x'])))
      expect(URL.createObjectURL).not.toHaveBeenCalled()
    })

    it('nor when it was leaving while a choice was being saved', async () => {
      let saved!: () => void
      a.auth.updateProfile.mockReturnValueOnce(new Promise<void>((ok) => { saved = ok }))
      const { unmount } = render(<ProfilePage />)
      await screen.findByText('Plus')
      a.auth.keptAvatars.mockResolvedValue(KEPT)
      fireEvent.click(screen.getByRole('button', { name: 'panda' }))
      unmount()
      await act(async () => saved())
      expect(URL.createObjectURL).not.toHaveBeenCalled()
    })

    it('leaving the page lets go of the pictures shown', async () => {
      a.auth.keptAvatars.mockResolvedValue(KEPT)
      const { container, unmount } = render(<ProfilePage />)
      await waitFor(() => expect(container.querySelectorAll('.kept-item img')).toHaveLength(2))
      unmount()
      expect((URL.revokeObjectURL as jest.Mock).mock.calls.flat().sort()).toEqual(['blob:1', 'blob:2'])
    })

    it('says so when they do not load, and can be tried again', async () => {
      a.auth.keptAvatars.mockRejectedValueOnce(new TypeError('Failed to fetch')).mockResolvedValue(KEPT)
      await renderPage()
      expect(await screen.findByRole('alert')).toHaveTextContent("Couldn't load your saved pictures.")
      fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
      expect(await screen.findAllByRole('button', { name: /^Use picture/ })).toHaveLength(2)
      expect(screen.queryByRole('alert')).toBeNull()
    })

    it('says so when one picture does not load; trying again fetches only that one', async () => {
      a.auth.keptAvatars.mockResolvedValue(KEPT)
      a.auth.keptAvatar.mockResolvedValueOnce(new Blob(['x'])).mockRejectedValueOnce(new TypeError('Failed to fetch'))
      await renderPage()
      expect(await screen.findByRole('alert')).toHaveTextContent("Couldn't load your saved pictures.")
      await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Try again' })))
      expect(a.auth.keptAvatar.mock.calls.flat()).toEqual(['k2', 'k1', 'k1'])
      expect(screen.queryByRole('alert')).toBeNull()
    })

    it('uploading reloads the list', async () => {
      await renderPage()
      await waitFor(() => expect(a.auth.keptAvatars).toHaveBeenCalledTimes(1))
      fireEvent.change(screen.getByLabelText('Upload a photo'), {
        target: { files: [new File(['x'], 'me.png', { type: 'image/png' })] },
      })
      await waitFor(() => expect(a.auth.keptAvatars).toHaveBeenCalledTimes(2))
    })
  })

  it('offers a copy of what is yours, also before deleting (row 159)', async () => {
    await renderPage()
    expect(screen.getAllByRole('link', { name: 'Download my data' })).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: 'Delete account…' }))
    const links = screen.getAllByRole('link', { name: 'Download my data' })
    expect(links).toHaveLength(2)
    for (const link of links) expect(link).toHaveAttribute('href', '/export')
  })

  it('delete needs the word DELETE', async () => {
    await renderPage()
    fireEvent.click(screen.getByRole('button', { name: 'Delete account…' }))
    expect(
      screen.getByText('Your diaries, entries and photos are deleted after 7 days. Log in during those 7 days to undo it.'),
    ).toBeInTheDocument()
    expect(
      screen.getByText("We keep only a random number and the dates, so a restored backup can't bring your account back."),
    ).toBeInTheDocument()
    const input = screen.getByLabelText('Type DELETE to confirm')
    const confirm = screen.getByRole('button', { name: 'Delete my account' })
    await waitFor(() => expect(a.auth.handoverOptions).toHaveBeenCalled())
    expect(confirm).toBeDisabled()
    for (const v of ['delete', 'DELET', 'DELETE ']) {
      fireEvent.change(input, { target: { value: v } })
      expect(confirm).toBeDisabled()
    }
    fireEvent.change(input, { target: { value: 'DELETE' } })
    await waitFor(() => expect(confirm).toBeEnabled())
    fireEvent.click(confirm)
    await waitFor(() => expect(a.auth.deleteAccount).toHaveBeenCalledWith(undefined))
    await waitFor(() => expect(a.auth.logout).toHaveBeenCalled())
    await waitFor(() => expect(navigateTo).toHaveBeenCalledWith('/login?deleted=' + encodeURIComponent('2026-11-24T17:04:00Z')))
    // No context logout: it would flip `user` and let the page's own redirect race the notice.
    expect(mockLogout).not.toHaveBeenCalled()
    expect(mockReplace).not.toHaveBeenCalled()
  })

  it('tells the sign-in page when a restore link was emailed (row 49)', async () => {
    a.auth.deleteAccount.mockResolvedValue({
      deletion_scheduled_for: '2026-11-24T17:04:00Z', handovers: {}, restore_link_emailed: true,
    })
    await renderPage()
    fireEvent.click(screen.getByRole('button', { name: 'Delete account…' }))
    fireEvent.change(screen.getByLabelText('Type DELETE to confirm'), { target: { value: 'DELETE' } })
    const confirm = screen.getByRole('button', { name: 'Delete my account' })
    await waitFor(() => expect(confirm).toBeEnabled())
    fireEvent.click(confirm)
    await waitFor(() =>
      expect(navigateTo).toHaveBeenCalledWith('/login?deleted=' + encodeURIComponent('2026-11-24T17:04:00Z') + '&emailed=1'),
    )
  })

  describe('hand-over choice', () => {
    const options = [
      { diary_id: 'd1', diary_name: 'Ava', members: [{ user_id: 'm1', name: 'Mom' }, { user_id: 'm2', name: 'Dad' }] },
      { diary_id: 'd2', diary_name: 'Trip', members: [{ user_id: 'm3', name: 'Sam' }] },
    ]
    async function open() {
      await renderPage()
      fireEvent.click(screen.getByRole('button', { name: 'Delete account…' }))
      fireEvent.change(screen.getByLabelText('Type DELETE to confirm'), { target: { value: 'DELETE' } })
    }

    it('shows radios with Delete it checked, and sends the picked pairs', async () => {
      a.auth.handoverOptions.mockResolvedValue(options)
      await open()
      expect(await screen.findByText('Ava is shared with Mom, Dad.')).toBeInTheDocument()
      const del = screen.getAllByRole('radio', { name: 'Delete it' })
      expect(del).toHaveLength(2)
      expect(del[0]).toBeChecked()
      fireEvent.click(screen.getByRole('radio', { name: 'Give it to Mom' }))
      expect(del[0]).not.toBeChecked()
      fireEvent.click(screen.getByRole('button', { name: 'Delete my account' }))
      await waitFor(() => expect(a.auth.deleteAccount).toHaveBeenCalledWith({ d1: 'm1' }))
    })

    it('tells the owner when the server did not record the choice', async () => {
      a.auth.handoverOptions.mockResolvedValue(options)
      a.auth.deleteAccount.mockResolvedValue({ deletion_scheduled_for: '2026-11-24T17:04:00Z', handovers: {} })
      await open()
      await screen.findByText('Ava is shared with Mom, Dad.')
      fireEvent.click(screen.getByRole('radio', { name: 'Give it to Mom' }))
      fireEvent.click(screen.getByRole('button', { name: 'Delete my account' }))
      expect(
        await screen.findByText(
          "Your choice of who gets your shared diaries didn't save. Restore your account from the sign-in page and try again.",
        ),
      ).toBeInTheDocument()
      expect(navigateTo).not.toHaveBeenCalledWith(expect.stringContaining('/login?deleted='))
    })

    it('goes on as usual when the server echoes the choice', async () => {
      a.auth.handoverOptions.mockResolvedValue(options)
      a.auth.deleteAccount.mockResolvedValue({ deletion_scheduled_for: '2026-11-24T17:04:00Z', handovers: { d1: 'm1' } })
      await open()
      await screen.findByText('Ava is shared with Mom, Dad.')
      fireEvent.click(screen.getByRole('radio', { name: 'Give it to Mom' }))
      fireEvent.click(screen.getByRole('button', { name: 'Delete my account' }))
      await waitFor(() => expect(navigateTo).toHaveBeenCalledWith('/login?deleted=' + encodeURIComponent('2026-11-24T17:04:00Z')))
    })

    it('reloads the choices when a chosen person no longer has access', async () => {
      a.auth.handoverOptions.mockResolvedValueOnce(options)
      a.auth.deleteAccount.mockRejectedValueOnce(new ApiError(422, 'invalid_handover', 'invalid_handover'))
      await open()
      await screen.findByText('Ava is shared with Mom, Dad.')
      fireEvent.click(screen.getByRole('radio', { name: 'Give it to Mom' }))
      a.auth.handoverOptions.mockResolvedValue([
        { diary_id: 'd1', diary_name: 'Ava', members: [{ user_id: 'm2', name: 'Dad' }] },
      ])
      fireEvent.click(screen.getByRole('button', { name: 'Delete my account' }))
      expect(
        await screen.findByText('Someone you chose no longer has access. Check your choices and try again.'),
      ).toBeInTheDocument()
      await waitFor(() => expect(screen.queryByRole('radio', { name: 'Give it to Mom' })).not.toBeInTheDocument())
      expect(screen.getByRole('radio', { name: 'Give it to Dad' })).toBeInTheDocument()
      expect(screen.getAllByRole('radio', { name: 'Delete it' })[0]).toBeChecked()
      expect(a.auth.handoverOptions).toHaveBeenCalledTimes(2)
    })

    it('sends nothing when every choice stays Delete it', async () => {
      a.auth.handoverOptions.mockResolvedValue(options)
      await open()
      await screen.findByText('Ava is shared with Mom, Dad.')
      fireEvent.click(screen.getByRole('button', { name: 'Delete my account' }))
      await waitFor(() => expect(a.auth.deleteAccount).toHaveBeenCalledWith(undefined))
    })

    it('keeps Delete disabled while loading and when loading fails', async () => {
      a.auth.handoverOptions.mockRejectedValue(new Error('boom'))
      await open()
      expect(screen.getByRole('button', { name: 'Delete my account' })).toBeDisabled()
      expect(await screen.findByText("Couldn't load your shared diaries. Try again.")).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Delete my account' })).toBeDisabled()
      expect(a.auth.deleteAccount).not.toHaveBeenCalled()
    })
  })

  it('Cancel closes the delete panel', async () => {
    await renderPage()
    fireEvent.click(screen.getByRole('button', { name: 'Delete account…' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByLabelText('Type DELETE to confirm')).not.toBeInTheDocument()
  })

  it('log out on all devices', async () => {
    await renderPage()
    fireEvent.click(screen.getByRole('button', { name: 'Log out on all devices' }))
    await waitFor(() => expect(navigateTo).toHaveBeenCalledWith('/login'))
    expect(a.auth.logoutAll.mock.invocationCallOrder[0]).toBeLessThan(mockLogout.mock.invocationCallOrder[0])
  })

  it('Google connect asks for calendar and returns to /profile', async () => {
    a.integrations.getGoogleAuthUrl.mockResolvedValue({ url: 'https://google.example/auth' })
    await renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Connect Google' }))
    await waitFor(() => expect(a.integrations.getGoogleAuthUrl).toHaveBeenCalledWith('calendar', '/profile'))
    expect(navigateTo).toHaveBeenCalledWith('https://google.example/auth')
  })

  it('shows the granted access in plain words', async () => {
    a.integrations.list.mockResolvedValue([
      { provider: 'google', revoked: false, google_email: 'g@x.com', scopes_granted: ['calendar.readonly', 'photospicker.mediaitems.readonly'], photos: true },
    ])
    await renderPage()
    expect(await screen.findByText('Access: Calendar, Google Photos')).toBeInTheDocument()
  })

  it('shows Calendar only when photos are not granted', async () => {
    a.integrations.list.mockResolvedValue([
      { provider: 'google', revoked: false, google_email: 'g@x.com', scopes_granted: ['calendar.readonly', 'mystery'], photos: false },
    ])
    await renderPage()
    expect(await screen.findByText('Access: Calendar')).toBeInTheDocument()
    expect(screen.queryByText(/Google Photos|mystery/)).not.toBeInTheDocument()
  })

  it('says none yet when no known access is granted', async () => {
    a.integrations.list.mockResolvedValue([
      { provider: 'google', revoked: false, google_email: 'g@x.com', scopes_granted: [], photos: false },
    ])
    await renderPage()
    expect(await screen.findByText('Access: none yet')).toBeInTheDocument()
  })

  it('Google disconnect reloads the list', async () => {
    a.integrations.list
      .mockResolvedValueOnce([{ provider: 'google', revoked: false, google_email: 'g@x.com', scopes_granted: [] }])
      .mockResolvedValue([])
    a.integrations.disconnectGoogle.mockResolvedValue(undefined)
    await renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Disconnect Google' }))
    await waitFor(() => expect(a.integrations.disconnectGoogle).toHaveBeenCalled())
    expect(await screen.findByRole('button', { name: 'Connect Google' })).toBeInTheDocument()
  })

  it('sends a signed-out visitor to /login', async () => {
    mockUser = null
    render(<ProfilePage />)
    await waitFor(() => expect(mockReplace).toHaveBeenCalledWith('/login'))
  })
})

describe('ProfilePage, row 61: settings follow the signed-in user', () => {
  it('shows the saved unit and icon on first paint', async () => {
    mockUser = { id: 'u1', email: 'pat@example.com', temperature_unit: 'C', avatar: { kind: 'icon', name: 'panda' } }
    await renderPage()
    expect(screen.getByRole('radio', { name: '° C' })).toBeChecked()
    expect(screen.getByRole('button', { name: 'panda' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('updates when the user is refreshed with new settings', async () => {
    const { rerender } = render(<ProfilePage />)
    await screen.findByText('Plus')
    expect(screen.getByRole('radio', { name: '° F' })).toBeChecked()
    mockUser = { id: 'u1', email: 'pat@example.com', temperature_unit: 'C', avatar: { kind: 'icon', name: 'panda' } }
    rerender(<ProfilePage />)
    expect(screen.getByRole('radio', { name: '° C' })).toBeChecked()
    expect(screen.getByRole('button', { name: 'panda' })).toHaveAttribute('aria-pressed', 'true')
  })
})

describe('Appearance', () => {
  const FAILED = "Couldn't save your appearance setting. Try again."
  const shown = () => document.documentElement.getAttribute('data-theme')
  beforeEach(() => act(() => setTheme('system')))

  function deferred() {
    let resolve!: (v?: unknown) => void
    let reject!: (e: unknown) => void
    const promise = new Promise((res, rej) => { resolve = res; reject = rej })
    return { promise, resolve, reject }
  }

  it('shows the choice in use', async () => {
    act(() => setTheme('dark'))
    await renderPage()
    expect(screen.getByRole('heading', { name: 'Appearance' })).toBeInTheDocument()
    expect(screen.getByLabelText('Dark')).toBeChecked()
  })

  it('changes the page at once and saves it to the account', async () => {
    const save = deferred()
    a.auth.updateProfile.mockReturnValue(save.promise)
    await renderPage()
    fireEvent.click(screen.getByLabelText('Dark'))
    expect(shown()).toBe('dark')
    expect(screen.getByLabelText('Dark')).toBeChecked()
    expect(a.auth.updateProfile).toHaveBeenCalledWith({ theme: 'dark' })
    await act(async () => save.resolve({}))
    expect(getTheme()).toBe('dark')
    expect(screen.queryByText(FAILED)).toBeNull()
  })

  it('puts the old choice back and says so when the save fails', async () => {
    act(() => setTheme('light'))
    a.auth.updateProfile.mockRejectedValue(new Error('down'))
    await renderPage()
    fireEvent.click(screen.getByLabelText('Dark'))
    expect(await screen.findByText(FAILED)).toBeInTheDocument()
    expect(getTheme()).toBe('light')
    expect(shown()).toBe('light')
    expect(screen.getByLabelText('Light')).toBeChecked()
    a.auth.updateProfile.mockResolvedValue({})
    fireEvent.click(screen.getByLabelText('Dark'))
    await waitFor(() => expect(screen.queryByText(FAILED)).toBeNull())
    expect(getTheme()).toBe('dark')
  })

  it('saves the last of several fast choices, one save at a time', async () => {
    const first = deferred()
    const second = deferred()
    a.auth.updateProfile.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
    await renderPage()
    fireEvent.click(screen.getByLabelText('Dark'))
    fireEvent.click(screen.getByLabelText('Match my device'))
    fireEvent.click(screen.getByLabelText('Light'))
    expect(a.auth.updateProfile).toHaveBeenCalledTimes(1)
    await act(async () => first.resolve({}))
    expect(a.auth.updateProfile.mock.calls.map((c) => c[0])).toEqual([{ theme: 'dark' }, { theme: 'light' }])
    await act(async () => second.resolve({}))
    expect(getTheme()).toBe('light')
    expect(a.auth.updateProfile).toHaveBeenCalledTimes(2)
  })

  it('goes back to the last choice that was saved, not the one before it', async () => {
    const first = deferred()
    const second = deferred()
    a.auth.updateProfile.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
    await renderPage()
    fireEvent.click(screen.getByLabelText('Dark'))
    fireEvent.click(screen.getByLabelText('Light'))
    await act(async () => first.resolve({}))
    await act(async () => second.reject(new Error('down')))
    expect(getTheme()).toBe('dark')
    expect(screen.getByText(FAILED)).toBeInTheDocument()
  })

  it('a profile read that started before the save does not undo it', async () => {
    const save = deferred()
    a.auth.updateProfile.mockReturnValue(save.promise)
    await renderPage()
    fireEvent.click(screen.getByLabelText('Dark'))
    act(() => setTheme('system')) // what an older /me answer would apply
    await act(async () => save.resolve({}))
    expect(getTheme()).toBe('dark')
  })

  it('works while another setting is being saved', async () => {
    a.auth.updateProfile.mockReturnValue(new Promise(() => {}))
    await renderPage()
    fireEvent.click(screen.getByLabelText('° C'))
    fireEvent.click(screen.getByLabelText('Dark'))
    expect(a.auth.updateProfile).toHaveBeenLastCalledWith({ theme: 'dark' })
  })
})

describe('ProfilePage: what someone who shares a diary with you may see', () => {
  it('says it plainly', async () => {
    await renderPage()
    expect(
      screen.getByText(
        'When someone shares a diary with you, they may see roughly when you last looked at it, like “Today” or “This week”, but never the time.',
      ),
    ).toBeInTheDocument()
  })
})

describe('ProfilePage contact link (row 111)', () => {
  it('links to Contact the developers', async () => {
    await renderPage()
    expect(screen.getByRole('link', { name: 'Contact the developers' })).toHaveAttribute('href', '/contact')
  })
})

describe('Notices (row 122)', () => {
  const comments = () => screen.getByRole('switch', { name: 'Comments and replies' })
  const reactions = () => screen.getByRole('switch', { name: 'Reactions' })

  it('shows what is saved', async () => {
    mockUser = { ...mockUser, notify_comments: true, notify_reactions: false }
    await renderPage()
    expect(comments()).toBeChecked()
    expect(reactions()).not.toBeChecked()
    expect(screen.getByText('Diary notifications tell you when a new draft is ready to look at, or a special day has no entry yet. Off means no notices. Comments and reactions still show on the entry, and drafts and special days in the diary.')).toBeInTheDocument()
  })

  it('each switch saves only its own', async () => {
    mockUser = { ...mockUser, notify_comments: true, notify_reactions: true }
    await renderPage()
    await act(async () => { fireEvent.click(reactions()) })
    expect(a.auth.updateProfile.mock.calls).toEqual([[{ notify_reactions: false }]])
    expect(mockRefreshUser).toHaveBeenCalled()
    expect(mockRefreshCounts).toHaveBeenCalledTimes(1) // the bell's number follows at once
    expect(reactions()).not.toBeChecked()
    expect(comments()).toBeChecked()
    await act(async () => { fireEvent.click(comments()) })
    expect(a.auth.updateProfile).toHaveBeenLastCalledWith({ notify_comments: false })
  })

  it('goes back and says so when it was not saved', async () => {
    mockUser = { ...mockUser, notify_comments: true, notify_reactions: true }
    a.auth.updateProfile.mockRejectedValue(new Error('down'))
    await renderPage()
    await act(async () => { fireEvent.click(comments()) })
    expect(comments()).toBeChecked()
    expect(screen.getByRole('alert')).toHaveTextContent("Couldn't save that. Try again.")
  })
})

describe('GIFs (row 158)', () => {
  const gifs = () => screen.getByRole('switch', { name: 'Show GIFs automatically' })

  it('shows what is saved and saves only its own', async () => {
    mockUser = { ...mockUser, show_gifs: true }
    await renderPage()
    expect(gifs()).toBeChecked()
    expect(gifs().closest('section')).toHaveAttribute('id', 'gifs') // the line under comments leads here
    await act(async () => { fireEvent.click(gifs()) })
    expect(a.auth.updateProfile.mock.calls).toEqual([[{ show_gifs: false }]])
    expect(mockRefreshUser).toHaveBeenCalled()
    expect(gifs()).not.toBeChecked()
    expect(screen.getByText('GIFs in comments come from KLIPY, which sees the internet address and browser of whoever one is shown to. Off means a GIF waits until you tap it.')).toBeInTheDocument()
  })

  it('goes back and says so when it was not saved', async () => {
    mockUser = { ...mockUser, show_gifs: true }
    a.auth.updateProfile.mockRejectedValue(new Error('down'))
    await renderPage()
    await act(async () => { fireEvent.click(gifs()) })
    expect(gifs()).toBeChecked()
    expect(screen.getByRole('alert')).toHaveTextContent("Couldn't save that. Try again.")
  })

  it('uses what the save answered: a second question that fails can’t undo it', async () => {
    mockUser = { ...mockUser, show_gifs: true }
    const saved = { ...mockUser, show_gifs: false }
    a.auth.updateProfile.mockResolvedValue(saved)
    await renderPage()
    await act(async () => { fireEvent.click(gifs()) })
    expect(mockRefreshUser).toHaveBeenCalledWith(saved)
  })

  it('opened there in a new tab, it waits for the page to be more than "Loading…"', async () => {
    const scroll = jest.fn()
    Element.prototype.scrollIntoView = scroll
    window.location.hash = '#gifs'
    mockLoading = true // the account arrives a moment before this is over
    const { rerender } = render(<ProfilePage />)
    mockLoading = false
    await act(async () => { rerender(<ProfilePage />) })
    expect(scroll).toHaveBeenCalledTimes(1)
    window.location.hash = ''
  })

  it.each([['#gifs', 1], ['', 0]])('opened at "%s" in a new tab, it goes to the switch %i times', async (hash, times) => {
    const scroll = jest.fn()
    Element.prototype.scrollIntoView = scroll
    window.location.hash = hash
    await renderPage()
    expect(scroll).toHaveBeenCalledTimes(times)
    if (times) expect(scroll.mock.contexts[0]).toBe(gifs().closest('section'))
    window.location.hash = ''
  })
})

describe('Diary notifications switch (row 128)', () => {
  const diary = () => screen.getByRole('switch', { name: 'Diary notifications' })

  it('shows what is saved, saves only its own, and the bell follows at once', async () => {
    mockUser = { ...mockUser, notify_diary: true }
    await renderPage()
    expect(diary()).toBeChecked()
    await act(async () => { fireEvent.click(diary()) })
    expect(a.auth.updateProfile.mock.calls).toEqual([[{ notify_diary: false }]])
    expect(mockRefreshCounts).toHaveBeenCalledTimes(1)
    expect(diary()).not.toBeChecked()
  })
})

describe('Weekly round-up switch (row 127)', () => {
  const roundup = () => screen.getByRole('switch', { name: 'Weekly round-up' })

  it('shows what is saved and saves only its own', async () => {
    mockUser = { ...mockUser, notify_roundup: true }
    await renderPage()
    expect(roundup()).toBeChecked()
    await act(async () => { fireEvent.click(roundup()) })
    expect(a.auth.updateProfile.mock.calls).toEqual([[{ notify_roundup: false }]])
    expect(roundup()).not.toBeChecked()
  })
})

it('leads to the special days (row 140)', async () => {
  render(<ProfilePage />)
  const link = await screen.findByRole('link', { name: 'Choose the days to suggest an entry for' })
  expect(link).toHaveAttribute('href', '/profile/special-days')
})

it('has a switch for the email before an entry shares itself (row 169)', async () => {
  mockUser = { ...mockUser, notify_self_share: true }
  await renderPage()
  const sw = screen.getByRole('switch', { name: 'Email before an entry shares itself' })
  expect(sw).toBeChecked()
  await act(async () => { fireEvent.click(sw) })
  expect(a.auth.updateProfile.mock.calls).toEqual([[{ notify_self_share: false }]])
})

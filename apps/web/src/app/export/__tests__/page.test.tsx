import { act, fireEvent, render, screen, within } from '@testing-library/react'
import ExportPage from '../page'
import { api, ApiError, type ExportOverview } from '@/lib/api'

jest.mock('@/lib/api', () => ({
  ...jest.requireActual('@/lib/api'),
  api: { dataExport: { overview: jest.fn(), ticket: jest.fn(), fetchFile: jest.fn() } },
}))
jest.mock('@/components/AppHeader', () => ({ __esModule: true, default: () => <header data-testid="app-header" /> }))
let mockAuth: { user: { id: string } | null; loading: boolean; pendingDeletion: boolean }
jest.mock('@/lib/auth-context', () => ({ useAuth: () => mockAuth }))
const mockReplace = jest.fn()
jest.mock('next/navigation', () => {
  const router = { replace: (to: string) => mockReplace(to) }
  return { useRouter: () => router }
})

const x = api.dataExport as unknown as Record<string, jest.Mock>
const file = (name: string, part: object, bytes = 210_000_000) => ({ name, bytes, part })
const EMMA = {
  id: 'd1', name: 'Emma’s Diary', entries: 27, photos: 180,
  files: [
    file('Emma’s Diary 2025.zip', { kind: 'diary', diary_id: 'd1', first: null, until: '2026-01-01' }),
    file('Emma’s Diary 2026.zip', { kind: 'diary', diary_id: 'd1', first: '2026-01-01', until: null }),
  ],
}
const LEO = { id: 'd2', name: 'Leo’s Diary', entries: 1, photos: 0, files: [] }
const page = (over: Partial<ExportOverview> = {}): ExportOverview => ({
  deletes_on: null,
  diaries: [EMMA, LEO],
  other: { photos: 13, files: [file('Your other photos.zip', { kind: 'photos', diary_id: null, first: null, until: null }, 25_000_000)] },
  ...over,
} as ExportOverview)

beforeEach(() => {
  jest.clearAllMocks()
  mockAuth = { user: { id: 'u1' }, loading: false, pendingDeletion: false }
  x.overview.mockResolvedValue(page())
  x.ticket.mockResolvedValue({ ticket: 'T' })
})

const show = async () => {
  render(<ExportPage />)
  await act(async () => {})
}
const box = (name: string | RegExp) => screen.getByRole('checkbox', { name })
const tick = async (name: string | RegExp) => {
  await act(async () => { fireEvent.click(box(name)) })
}
const files = () => {
  const list = screen.queryByRole('list', { name: 'Your files' })
  return list ? within(list).getAllByRole('listitem').map((li) => li.querySelector('.export-file-name')!.textContent) : []
}
const download = async (name: string) => {
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: `Download ${name}` })) })
}

it('starts with everything but CSV', async () => {
  await show()
  for (const name of [/Emma’s Diary/, /Leo’s Diary/, /Your other photos/, /Drafts/, /Your account/, 'JSON']) expect(box(name)).toBeChecked()
  expect(box('CSV')).not.toBeChecked()
  expect(screen.getByText('27 entries, 180 photos')).toBeInTheDocument()
  expect(files()).toEqual(['Perfect Day data.zip', 'Emma’s Diary 2025.zip', 'Emma’s Diary 2026.zip', 'Your other photos.zip'])
  expect(screen.getByText('210.0 MB', { selector: 'li:nth-child(2) *' })).toBeInTheDocument()
})

it('sends what is ticked, and says where to look', async () => {
  await show()
  await tick(/Leo’s Diary/)
  await tick('CSV')
  await tick(/Your account/)
  await download('Perfect Day data.zip')
  expect(x.ticket).toHaveBeenCalledWith(
    { kind: 'data' },
    { diary_ids: ['d1'], other_photos: true, account: false, drafts: true, as_json: true, as_csv: true },
  )
  expect(x.fetchFile).toHaveBeenCalledWith('T', expect.any(Function))
  expect(screen.getByRole('status')).toHaveTextContent('Perfect Day data.zip has started. Look in your browser’s downloads.')
  await download('Emma’s Diary 2026.zip')
  expect(x.ticket).toHaveBeenLastCalledWith(EMMA.files[1].part, expect.anything())
})

it('without JSON and CSV there is no data file', async () => {
  await show()
  await tick('JSON')
  expect(files()).not.toContain('Perfect Day data.zip')
  await tick('CSV')
  expect(files()).toContain('Perfect Day data.zip')
})

it('what is unticked has no files', async () => {
  await show()
  await tick(/Emma’s Diary/)
  await tick(/Your other photos/)
  expect(files()).toEqual(['Perfect Day data.zip'])
  await tick('JSON')
  expect(files()).toEqual([])
  expect(screen.getByText('Tick something to download.')).toBeInTheDocument()
})

it('asks again without drafts: some files are then smaller, or others', async () => {
  await show()
  expect(x.overview).toHaveBeenLastCalledWith(true)
  await tick(/Emma’s Diary/)
  x.overview.mockResolvedValue(page({ other: { photos: 14, files: page().other.files } }))
  await tick(/Drafts/)
  expect(x.overview).toHaveBeenLastCalledWith(false)
  expect(screen.getByText('14 photos, not in a diary of yours')).toBeInTheDocument()
  expect(box(/Emma’s Diary/)).not.toBeChecked() // as they left it
})

it.each([
  ['download_running', 'Another download of yours is still running. Try again when it is done.'],
  ['exports_busy', 'Others are downloading right now. Try again in a few minutes.'],
  ['not_found', 'That file has changed. Reload this page and try again.'],
  ['account_unavailable', 'The download didn’t start. Try again in a few minutes.'],
])('says why it did not start: %s', async (code, words) => {
  x.ticket.mockRejectedValue(new ApiError(409, code, code))
  await show()
  await download('Perfect Day data.zip')
  expect(screen.getByRole('alert')).toHaveTextContent(words)
  expect(screen.getByRole('status')).toBeEmptyDOMElement()
  expect(screen.getByRole('button', { name: 'Download Perfect Day data.zip' })).toBeEnabled()
})

it('takes it back when no file came', async () => {
  await show()
  await download('Perfect Day data.zip')
  await act(async () => { x.fetchFile.mock.calls[0][1]() })
  expect(screen.getByRole('status')).toBeEmptyDOMElement()
  expect(screen.getByRole('alert')).toHaveTextContent('The download didn’t start.')
})

it('says what is left out', async () => {
  await show()
  expect(screen.getByText(/Recently deleted/)).toBeInTheDocument()
})

it('while the account is being closed: the day it goes, the way back, and no app header', async () => {
  mockAuth.pendingDeletion = true
  x.overview.mockResolvedValue(page({ deletes_on: '2027-01-06T17:04:00Z' }))
  await show()
  expect(screen.getByText(/Your account will be deleted on Jan 6 at .*\. Downloading doesn’t change that\./)).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Restore my account or sign out' })).toHaveAttribute('href', '/profile')
  expect(screen.queryByTestId('app-header')).toBeNull()
})

it('says so when it can’t load, and tries again', async () => {
  x.overview.mockRejectedValueOnce(new Error('x'))
  await show()
  expect(screen.getByRole('alert')).toHaveTextContent('Couldn’t load this.')
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Try again' })) })
  expect(files()).toHaveLength(4)
})

it('signed out: to the sign-in page', async () => {
  mockAuth.user = null
  await show()
  expect(mockReplace).toHaveBeenCalledWith('/login')
  expect(x.overview).not.toHaveBeenCalled()
})

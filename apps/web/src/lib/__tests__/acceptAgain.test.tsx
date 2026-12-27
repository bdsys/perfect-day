/**
 * Row 133, the web side whole: the real API client, provider and screen against a stand-in
 * server. A session that is open when the terms change meets the agreement at its next
 * request, loses nothing that was typed, and the request it was making goes through.
 */
import { useEffect, useState } from 'react'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { AuthProvider, useAuth } from '../auth-context'
import { api, setAccessToken } from '../api'

jest.mock('@/lib/push', () => ({ syncPush: jest.fn(), forgetHere: jest.fn().mockResolvedValue(null) }))
jest.mock('@/lib/navigate', () => ({ navigateTo: jest.fn() }))
let mockPathname = '/entries/e1'
jest.mock('next/navigation', () => ({ usePathname: () => mockPathname }))

const ZONE = Intl.DateTimeFormat().resolvedOptions().timeZone
const CHANGE = 'A new company prints photo books.'

/** The server: `latest` is the newest change, `accepted` what this account agreed to. */
const server = { latest: 1, accepted: 1, calls: [] as string[], bodies: [] as unknown[] }

const reply = (status: number, body: unknown) => ({ ok: status < 400, status, json: async () => body, blob: async () => body })
const changes = () => (server.accepted < server.latest ? [CHANGE] : [])
const profile = () => ({
  id: 'u1', email: 'a@example.com', display_name: null, avatar: { kind: 'initial' }, theme: 'system', time_zone: ZONE,
  deletion_scheduled_for: null, ai_agreed_at: '2026-12-23T09:00:00Z',
  agreement_needed: server.accepted < server.latest, agreement_version: server.latest, agreement_changes: changes(),
})

async function answer(url: string, init: RequestInit = {}) {
  const path = url.replace(/^https?:\/\/[^/]+/, '')
  const call = `${init.method ?? 'GET'} ${path}`
  server.calls.push(call)
  if (path === '/v1/auth/refresh') return reply(200, { access_token: 't' })
  if (path === '/v1/auth/me') return reply(200, profile())
  if (path === '/v1/auth/logout') return reply(204, null)
  if (path === '/v1/auth/ai-agreement') {
    server.accepted = JSON.parse(String(init.body)).version
    return reply(200, profile())
  }
  if (server.accepted < server.latest) {
    return reply(403, {
      error: { code: 'agreement_required', message: 'Reload this page.', details: { version: server.latest, changes: changes() } },
    })
  }
  if (init.body) server.bodies.push(JSON.parse(String(init.body)))
  return reply(200, { id: 'e1', body_markdown: 'As saved.' })
}

function Editor() {
  const { user, refreshUser } = useAuth()
  const [text, setText] = useState('')
  const [note, setNote] = useState('')
  // As the entry, settings and rule pages do: load, and fill the form, whenever `user` changes.
  useEffect(() => {
    if (user) api.entries.get('e1').then((e) => setText(e.body_markdown ?? ''), () => {})
  }, [user])
  if (!user) return <p>Loading…</p>
  const save = () =>
    api.entries.patch('e1', { body_markdown: text }).then(() => setNote('Saved'), (e: Error) => setNote(`Failed: ${e.message}`))
  return (
    <main>
      <textarea aria-label="Story" value={text} onChange={(e) => setText(e.target.value)} />
      <button onClick={save}>Save</button>
      <button onClick={() => void refreshUser()}>Reread</button>
      <p>{note}</p>
    </main>
  )
}

const page = () => <AuthProvider><Editor /></AuthProvider>
const agreement = () => screen.queryByRole('heading', { name: 'Before you go on' })
const count = (call: string) => server.calls.filter((c) => c === call).length

async function openAndType() {
  const view = render(page())
  const story = await screen.findByLabelText('Story')
  await waitFor(() => expect(story).toHaveValue('As saved.'))
  fireEvent.change(story, { target: { value: 'We fed the ducks.' } })
  return view
}

async function agree() {
  fireEvent.click(screen.getByRole('checkbox'))
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'I agree' })))
}

beforeEach(() => {
  mockPathname = '/entries/e1'
  Object.assign(server, { latest: 1, accepted: 1, calls: [], bodies: [] })
  setAccessToken('t')
  global.fetch = jest.fn(answer) as unknown as typeof fetch
})

it('someone writing when the terms change: agrees, and what they wrote is saved', async () => {
  await openAndType()
  server.latest = 2
  fireEvent.click(screen.getByText('Save'))

  await waitFor(() => expect(agreement()).toBeInTheDocument())
  expect(screen.getByText(CHANGE)).toBeInTheDocument()
  expect(screen.getByText(/Anything you were writing is still here/)).toBeInTheDocument()
  expect(screen.getByLabelText('Story')).not.toBeVisible()
  expect(server.bodies).toEqual([])

  await agree()

  await waitFor(() => expect(screen.getByText('Saved')).toBeVisible())
  expect(agreement()).toBeNull()
  expect(screen.getByLabelText('Story')).toHaveValue('We fed the ducks.')
  expect(server.bodies).toEqual([{ body_markdown: 'We fed the ducks.' }])
  expect(server.accepted).toBe(2)
})

it('found out from the profile instead: the page still keeps what was typed', async () => {
  await openAndType()
  server.latest = 2
  await act(async () => fireEvent.click(screen.getByText('Reread')))
  expect(agreement()).toBeInTheDocument()
  await agree()
  await waitFor(() => expect(agreement()).toBeNull())
  await act(async () => { await new Promise((r) => setTimeout(r, 20)) }) // a reload would land
  expect(screen.getByLabelText('Story')).toHaveValue('We fed the ducks.')
})

it('asked by something in the background, with nothing saved yet: the page does not load again', async () => {
  await openAndType()
  server.latest = 2
  act(() => void api.feed.summary().catch(() => {}))
  await waitFor(() => expect(agreement()).toBeInTheDocument())
  await agree()
  await waitFor(() => expect(agreement()).toBeNull())
  await act(async () => { await new Promise((r) => setTimeout(r, 20)) })
  expect(screen.getByLabelText('Story')).toHaveValue('We fed the ducks.')
  expect(count('GET /v1/entries/e1')).toBe(1)
})

it('opened after the change: the agreement, with no page behind it', async () => {
  server.latest = 2
  render(page())
  await waitFor(() => expect(agreement()).toBeInTheDocument())
  expect(screen.queryByLabelText('Story')).toBeNull()
  expect(screen.queryByText(/Anything you were writing/)).toBeNull()
  await agree()
  expect(await screen.findByLabelText('Story')).toBeVisible()
})

it('signing out instead gives up the save', async () => {
  await openAndType()
  server.latest = 2
  fireEvent.click(screen.getByText('Save'))
  await waitFor(() => expect(agreement()).toBeInTheDocument())
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Sign out' })))
  await waitFor(() => expect(agreement()).toBeNull())
  expect(server.bodies).toEqual([])
  expect(count('PATCH /v1/entries/e1')).toBe(1)
})

it('leaving the page gives up the save; the next page asks for itself', async () => {
  const view = await openAndType()
  server.latest = 2
  fireEvent.click(screen.getByText('Save'))
  await waitFor(() => expect(agreement()).toBeInTheDocument())
  mockPathname = '/profile'
  view.rerender(page())
  expect(await screen.findByText('Failed: Reload this page.')).toBeVisible()
  expect(agreement()).toBeNull()
})

it('on a page that stays open, a refused request just fails', async () => {
  mockPathname = '/profile'
  await openAndType()
  server.latest = 2
  fireEvent.click(screen.getByText('Save'))
  expect(await screen.findByText('Failed: Reload this page.')).toBeVisible()
  expect(agreement()).toBeNull()
})

it('a page that polls asks the server once while the agreement is up', async () => {
  await openAndType()
  server.latest = 2
  const loaded = count('GET /v1/entries/e1')
  const polls = [api.entries.get('e1'), api.entries.get('e1')]
  await waitFor(() => expect(agreement()).toBeInTheDocument())
  for (let i = 0; i < 50; i++) polls.push(api.entries.get('e1'))
  const before = count('GET /v1/entries/e1')
  expect(before - loaded).toBeLessThanOrEqual(2)
  await agree()
  await act(async () => { await Promise.all(polls) })
  expect(count('GET /v1/entries/e1')).toBeLessThanOrEqual(before + 2)
})

it('a server from before row 133 blocks nobody who agreed', async () => {
  const old = profile() as Record<string, unknown>
  delete old.agreement_needed
  ;(global.fetch as jest.Mock).mockImplementation((url: string, init?: RequestInit) =>
    url.endsWith('/v1/auth/me') ? Promise.resolve(reply(200, old)) : answer(url, init))
  render(page())
  expect(await screen.findByLabelText('Story')).toBeVisible()
})

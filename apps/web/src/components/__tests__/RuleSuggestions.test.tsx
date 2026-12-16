import { render, screen, fireEvent, act, within } from '@testing-library/react'
import { RuleSuggestions } from '../RuleSuggestions'
import { api, ApiError, type RuleSuggestion } from '../../lib/api'
import { readOnlyBanner } from '../../lib/plan'

jest.mock('../../lib/api', () => {
  const actual = jest.requireActual('../../lib/api')
  return {
    ...actual,
    api: { rules: { suggestionsReady: jest.fn(), suggest: jest.fn(), create: jest.fn() } },
  }
})

const suggestionsReady = api.rules.suggestionsReady as jest.Mock
const suggest = api.rules.suggest as jest.Mock
const create = api.rules.create as jest.Mock
const onAdded = jest.fn()

const SENDS = 'Sends the titles and places of events behind your published entries to the AI.'
const TOO_FEW = 'Publish at least 3 entries made from calendar events to use this.'
const FAILED = "Couldn't get suggestions. Try again."

const swim: RuleSuggestion = {
  name: 'Events called Swim',
  condition: { op: 'AND', children: [{ field: 'title', op: 'equals', value: 'Swim' }] },
  matched_count: 12,
  examples: [
    { summary: 'Swim', date: '2026-11-29', location: 'City Pool' },
    { summary: 'Swim', date: null, location: '' },
  ],
}
const park: RuleSuggestion = {
  name: 'Events with park in the place',
  condition: { op: 'AND', children: [{ field: 'location', op: 'contains_word', value: 'park' }] },
  matched_count: 1,
  examples: [{ summary: '', date: '2026-11-28', location: 'Riverside Park' }],
}

const button = () => screen.getByRole('button', { name: 'Generate rules with AI' })
const dialog = () => screen.getByRole('dialog')
const item = (name: string) => screen.getByRole('listitem', { name })
const inItem = (name: string, label: string) => within(item(name)).getByRole('button', { name: new RegExp(`^${label}`) })

async function show(props: Partial<Parameters<typeof RuleSuggestions>[0]> = {}) {
  const view = render(
    <RuleSuggestions diaryId="d1" readOnlyReason={null} aiDraftsLimit={null} onAdded={onAdded} {...props} />,
  )
  await act(async () => {})
  return view
}
async function tap(el: HTMLElement) {
  await act(async () => { fireEvent.click(el) })
}
async function open(props = {}) {
  const view = await show(props)
  button().focus()
  await tap(button())
  return view
}

beforeEach(() => {
  jest.clearAllMocks()
  suggestionsReady.mockResolvedValue({ ready: true })
  suggest.mockResolvedValue({ suggestions: [swim, park] })
  create.mockResolvedValue({ id: 'r1', source: 'ai' })
})

describe('the button', () => {
  it('asks the AI nothing until it is tapped, and says what it sends first', async () => {
    await show()
    expect(suggestionsReady).toHaveBeenCalledWith('d1')
    expect(suggest).not.toHaveBeenCalled()
    expect(button()).toBeEnabled()
    expect(screen.getByText(SENDS)).toBeInTheDocument()
    expect(button()).toHaveAccessibleDescription(SENDS)
  })

  it('is gray with the reason when there are too few entries', async () => {
    suggestionsReady.mockResolvedValue({ ready: false })
    await show()
    expect(button()).toBeDisabled()
    expect(screen.getByText(TOO_FEW)).toBeInTheDocument()
    expect(button()).toHaveAccessibleDescription(TOO_FEW)
    expect(screen.queryByText(SENDS)).toBeNull()
  })

  it('is gray with the reason when the diary is read-only', async () => {
    await show({ readOnlyReason: readOnlyBanner('Free') })
    expect(button()).toBeDisabled()
    expect(button()).toHaveAccessibleDescription(readOnlyBanner('Free'))
  })

  it('is not there until it is known, or when that fails', async () => {
    suggestionsReady.mockRejectedValue(new Error('down'))
    expect((await show()).container).toBeEmptyDOMElement()
  })

  it('says it is thinking, and a second tap sends nothing', async () => {
    let answer: (v: unknown) => void = () => {}
    suggest.mockReturnValue(new Promise((r) => { answer = r }))
    await open()
    const waiting = screen.getByRole('button', { name: 'Thinking…' })
    expect(waiting).toHaveAttribute('aria-disabled', 'true')
    await tap(waiting)
    expect(suggest).toHaveBeenCalledTimes(1)
    await act(async () => answer({ suggestions: [swim] }))
    expect(dialog()).toBeInTheDocument()
    expect(button()).toBeInTheDocument()
  })
})

describe('no suggestions', () => {
  it('nothing left', async () => {
    suggest.mockResolvedValue({ suggestions: [] })
    await open()
    expect(screen.getByText('No new rules to suggest right now.')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('No new rules to suggest right now.')
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it.each([
    ['an outage', new ApiError(502, 'x', 'suggestions_failed'), FAILED],
    ['no connection', new TypeError('Failed to fetch'), FAILED],
    ['too many requests of any kind', new ApiError(429, 'slow down'), FAILED],
    ["today's tries used", new ApiError(429, 'x', 'suggestion_limit'), "You've used today's 5 tries. Try again tomorrow."],
    ['no agreement to the AI yet (row 112)', new ApiError(409, 'x', 'ai_agreement_required'), 'Agree to the AI first: reload the page.'],
    ['read-only by now', new ApiError(403, 'x', 'tier_limit', { source: 'diary_read_only' }), readOnlyBanner(null)],
  ])('%s', async (_, error, words) => {
    suggest.mockRejectedValue(error)
    await open()
    expect(screen.getByRole('alert')).toHaveTextContent(words)
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(button()).toBeEnabled()
  })

  it('too few entries by now', async () => {
    suggest.mockRejectedValue(new ApiError(409, 'x', 'not_enough_entries'))
    await open()
    expect(button()).toBeDisabled()
    expect(screen.getByText(TOO_FEW)).toBeInTheDocument()
  })

  it('a new try clears the old message', async () => {
    suggest.mockRejectedValueOnce(new ApiError(502, 'x', 'suggestions_failed'))
    await open()
    await tap(button())
    expect(screen.queryByText(FAILED)).toBeNull()
    expect(dialog()).toBeInTheDocument()
  })
})

describe('the pop-up', () => {
  it('shows each suggestion with its count and examples', async () => {
    await open()
    expect(dialog()).toHaveAttribute('aria-modal', 'true')
    expect(dialog()).toHaveAccessibleName('Suggested rules')
    expect(screen.getByText('Added rules work from now on.')).toBeInTheDocument()
    const one = within(item('Events called Swim'))
    expect(one.getByText('Would have matched 12 events in the last 90 days.')).toBeInTheDocument()
    const day = new Date('2026-11-29T00:00:00').toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
    expect(one.getByText(`${day}: Swim`)).toBeInTheDocument()
    expect(one.getByText('Swim')).toBeInTheDocument()
    expect(one.queryByText(/City Pool/)).toBeNull()
    expect(within(item('Events with park in the place')).getByText('Would have matched 1 event in the last 90 days.')).toBeInTheDocument()
  })

  it('shows the place when the rule is about places', async () => {
    await open()
    expect(within(item('Events with park in the place')).getByText(/\(No title\), Riverside Park$/)).toBeInTheDocument()
  })

  it('has the AI drafts line only on a plan with a limit', async () => {
    const { unmount } = await open()
    expect(screen.queryByText(/AI drafts a month/)).toBeNull()
    unmount()
    await open({ aiDraftsLimit: 5 })
    expect(screen.getByText('Each new entry uses 1 of your 5 AI drafts a month.')).toBeInTheDocument()
  })

  it('Add saves that rule, says so and tells the page', async () => {
    await open()
    await tap(inItem('Events called Swim', 'Add'))
    expect(create).toHaveBeenCalledTimes(1)
    expect(create).toHaveBeenCalledWith('d1', { name: 'Events called Swim', condition: swim.condition, source: 'ai' })
    expect(onAdded).toHaveBeenCalledWith({ id: 'r1', source: 'ai' })
    expect(within(item('Events called Swim')).getByRole('status')).toHaveTextContent('Added')
    expect(within(item('Events called Swim')).queryByRole('button')).toBeNull()
    expect(item('Events with park in the place')).toBeInTheDocument()
    expect(dialog()).toHaveFocus()
  })

  it('a second tap on Add sends nothing', async () => {
    create.mockReturnValue(new Promise(() => {}))
    await open()
    await tap(inItem('Events called Swim', 'Add'))
    await tap(inItem('Events called Swim', 'Add'))
    expect(create).toHaveBeenCalledTimes(1)
  })

  it('names each Add and Skip after its rule', async () => {
    await open()
    expect(screen.getByRole('button', { name: 'Add Events called Swim' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Skip Events with park in the place' })).toBeInTheDocument()
  })

  it('Skip removes it and saves nothing; skipping the last one closes', async () => {
    await open()
    await tap(inItem('Events called Swim', 'Skip'))
    expect(screen.queryByText('Events called Swim')).toBeNull()
    expect(dialog()).toHaveFocus()
    await tap(inItem('Events with park in the place', 'Skip'))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(button()).toHaveFocus()
    expect(create).not.toHaveBeenCalled()
    expect(onAdded).not.toHaveBeenCalled()
  })

  it('Add can be tried again after it fails', async () => {
    create.mockRejectedValueOnce(new Error('down'))
    await open()
    await tap(inItem('Events called Swim', 'Add'))
    expect(within(item('Events called Swim')).getByRole('alert')).toHaveTextContent("Couldn't add it. Try again.")
    expect(onAdded).not.toHaveBeenCalled()
    await tap(inItem('Events called Swim', 'Add'))
    expect(onAdded).toHaveBeenCalledTimes(1)
    expect(within(item('Events called Swim')).queryByRole('alert')).toBeNull()
  })

  it('says so when the diary is read-only by now', async () => {
    create.mockRejectedValue(new ApiError(403, 'x', 'tier_limit', { source: 'diary_read_only' }))
    await open()
    await tap(inItem('Events called Swim', 'Add'))
    expect(screen.getByRole('alert')).toHaveTextContent(readOnlyBanner(null))
  })

  it('still tells the page when it is closed before the save ends', async () => {
    let saved: (v: unknown) => void = () => {}
    create.mockReturnValue(new Promise((r) => { saved = r }))
    await open()
    await tap(inItem('Events called Swim', 'Add'))
    await tap(screen.getByRole('button', { name: 'Close' }))
    await act(async () => saved({ id: 'r1' }))
    expect(onAdded).toHaveBeenCalledWith({ id: 'r1' })
  })

  it('says so when it is closed before the save fails', async () => {
    let fail: (e: unknown) => void = () => {}
    create.mockReturnValue(new Promise((_, r) => { fail = r }))
    await open()
    await tap(inItem('Events called Swim', 'Add'))
    await tap(screen.getByRole('button', { name: 'Close' }))
    await act(async () => fail(new Error('down')))
    expect(screen.getByRole('alert')).toHaveTextContent('Couldn\'t add "Events called Swim".')
    expect(onAdded).not.toHaveBeenCalled()
  })

  it('a late save does not mark the next list', async () => {
    let saved: (v: unknown) => void = () => {}
    create.mockReturnValueOnce(new Promise((r) => { saved = r }))
    await open()
    await tap(inItem('Events called Swim', 'Add'))
    await tap(screen.getByRole('button', { name: 'Close' }))
    suggest.mockResolvedValue({ suggestions: [park] })
    await tap(button())
    await act(async () => saved({ id: 'r1' }))
    expect(inItem('Events with park in the place', 'Add')).toBeEnabled()
  })

  it('takes the focus, keeps Tab inside, and gives the focus back', async () => {
    await open()
    expect(dialog()).toHaveFocus()
    const inside = within(dialog()).getAllByRole('button')
    const last = inside[inside.length - 1]
    last.focus()
    fireEvent.keyDown(last, { key: 'Tab' })
    expect(inside[0]).toHaveFocus()
    fireEvent.keyDown(inside[0], { key: 'Tab', shiftKey: true })
    expect(last).toHaveFocus()
    dialog().focus()
    fireEvent.keyDown(dialog(), { key: 'Tab', shiftKey: true })
    expect(last).toHaveFocus()
    await act(async () => { fireEvent.keyDown(last, { key: 'Escape' }) })
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(button()).toHaveFocus()
  })

  it('keeps the keyboard when the dark area is tapped or the focus gets out', async () => {
    await open()
    // Not prevented, the browser would move the focus to the page behind.
    expect(fireEvent.mouseDown(dialog().parentElement as HTMLElement)).toBe(false)
    expect(fireEvent.mouseDown(screen.getByText('Events called Swim'))).toBe(true)
    ;(document.activeElement as HTMLElement).blur()
    fireEvent.keyDown(document.body, { key: 'Tab' })
    expect(within(dialog()).getAllByRole('button')[0]).toHaveFocus()
    ;(document.activeElement as HTMLElement).blur()
    await act(async () => { fireEvent.keyDown(document.body, { key: 'Escape' }) })
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(button()).toHaveFocus()
  })

  it('Close closes; a tap outside does not', async () => {
    await open()
    await tap(dialog().parentElement as HTMLElement)
    expect(dialog()).toBeInTheDocument()
    await tap(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

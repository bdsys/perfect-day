import { render, screen, fireEvent, act } from '@testing-library/react'
import { AlwaysAddCard } from '../AlwaysAddCard'
import { api, ApiError } from '../../lib/api'

jest.mock('../../lib/api', () => {
  const actual = jest.requireActual('../../lib/api')
  return { ...actual, api: { rules: { getAlways: jest.fn(), makeAlways: jest.fn() } } }
})

const getAlways = api.rules.getAlways as jest.Mock
const makeAlways = api.rules.makeAlways as jest.Mock
const yes = () => screen.getByRole('button', { name: 'Yes, always' })
const no = () => screen.getByRole('button', { name: 'No' })

async function show(aiDraftsLimit: number | null = null) {
  const view = render(<AlwaysAddCard entryId="e1" diaryId="d1" aiDraftsLimit={aiDraftsLimit} />)
  await act(async () => {})
  return view
}
async function tap(button: HTMLElement) {
  await act(async () => { fireEvent.click(button) })
}

beforeEach(() => {
  getAlways.mockReset().mockResolvedValue({ title: 'Soccer practice' })
  makeAlways.mockReset().mockResolvedValue({ id: 'r1' })
})

describe('AlwaysAddCard', () => {
  it('asks about the event', async () => {
    await show()
    expect(getAlways).toHaveBeenCalledWith('e1')
    expect(screen.getByText('Always add "Soccer practice"?')).toBeInTheDocument()
    expect(yes()).toBeEnabled()
    expect(no()).toBeEnabled()
    expect(makeAlways).not.toHaveBeenCalled()
  })

  it('shows nothing when there is nothing to ask', async () => {
    getAlways.mockResolvedValue({ title: null })
    expect((await show()).container).toBeEmptyDOMElement()
  })

  it('shows nothing when the question cannot load', async () => {
    getAlways.mockRejectedValue(new Error('down'))
    expect((await show()).container).toBeEmptyDOMElement()
  })

  it('No hides the card and saves nothing', async () => {
    const { container } = await show()
    await tap(no())
    expect(container).toBeEmptyDOMElement()
    expect(makeAlways).not.toHaveBeenCalled()
  })

  it('Yes sends the title it showed and says so', async () => {
    await show()
    await tap(yes())
    expect(makeAlways).toHaveBeenCalledWith('e1', 'Soccer practice')
    expect(screen.getByRole('status')).toHaveTextContent(/^Added\. You can change it on the rules page$/)
    expect(screen.getByRole('link', { name: 'rules page' })).toHaveAttribute('href', '/diaries/d1/rules')
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('cannot be tapped twice while it is being sent', async () => {
    let finish: (rule: unknown) => void = () => {}
    makeAlways.mockReturnValue(new Promise((resolve) => { finish = resolve }))
    await show()
    await tap(yes())
    expect(yes()).toBeDisabled()
    expect(no()).toBeDisabled()
    await act(async () => finish({ id: 'r1' }))
    expect(screen.getByRole('status')).toHaveTextContent(/^Added\./)
  })

  it('is one group named by the question, and moves the keyboard to the answer', async () => {
    await show()
    expect(screen.getByRole('group', { name: 'Always add "Soccer practice"?' })).toContainElement(yes())
    const status = screen.getByRole('status') // there before its text, so it is read out
    expect(status).toBeEmptyDOMElement()
    yes().focus()
    await tap(yes())
    expect(screen.getByRole('status')).toBe(status)
    expect(status).toHaveFocus()
  })

  it.each([403, 404])('hides on a %i, which trying again cannot fix', async (code) => {
    makeAlways.mockRejectedValueOnce(new ApiError(code, 'no'))
    const { container } = await show()
    await tap(yes())
    expect(container).toBeEmptyDOMElement()
  })

  it('a failed Yes can be tried again', async () => {
    makeAlways.mockRejectedValueOnce(new ApiError(500, 'boom'))
    await show()
    await tap(yes())
    expect(screen.getByRole('alert')).toHaveTextContent("Couldn't add it. Try again.")
    await tap(yes())
    expect(screen.getByRole('status')).toHaveTextContent(/^Added\./)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('asks about the new title when the event was renamed', async () => {
    makeAlways.mockRejectedValueOnce(new ApiError(409, 'not_offered'))
    await show()
    getAlways.mockResolvedValue({ title: 'Soccer game' })
    await tap(yes())
    expect(screen.getByText('Always add "Soccer game"?')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    await tap(yes())
    expect(makeAlways).toHaveBeenLastCalledWith('e1', 'Soccer game')
  })

  it.each([
    ['there is nothing to ask any more', () => getAlways.mockResolvedValue({ title: null })],
    ['it cannot ask again', () => getAlways.mockRejectedValue(new Error('down'))],
  ])('hides when %s', async (_, change) => {
    makeAlways.mockRejectedValueOnce(new ApiError(409, 'not_offered'))
    const { container } = await show()
    change()
    await tap(yes())
    expect(container).toBeEmptyDOMElement()
  })

  it('says what each entry uses on a plan with a monthly AI limit, until it is answered', async () => {
    await show(5)
    const note = screen.getByText('Each new entry uses 1 of your 5 AI drafts a month.')
    expect(screen.getByRole('button', { name: 'Yes, always' })).toHaveAccessibleDescription(note.textContent!)
    await tap(yes())
    expect(screen.queryByText(/AI drafts/)).not.toBeInTheDocument()
  })

  it('says nothing about AI drafts on a plan without a limit', async () => {
    await show(null)
    expect(screen.queryByText(/AI drafts/)).not.toBeInTheDocument()
  })

  it('wraps a long title with no spaces', async () => {
    const title = 'x'.repeat(300)
    getAlways.mockResolvedValue({ title })
    await show()
    expect(screen.getByText(`Always add "${title}"?`)).toHaveStyle({ overflowWrap: 'anywhere' })
  })
})

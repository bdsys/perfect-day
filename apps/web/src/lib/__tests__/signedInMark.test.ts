import { markSignedIn, SIGNED_IN_ATTR, SIGNED_IN_KEY, SIGNED_IN_MARK_SCRIPT } from '../signedInMark'

const marked = () => document.documentElement.hasAttribute(SIGNED_IN_ATTR)
const runScript = () => new Function(SIGNED_IN_MARK_SCRIPT)()

beforeEach(() => {
  localStorage.clear()
  document.documentElement.removeAttribute(SIGNED_IN_ATTR)
})
afterEach(() => jest.restoreAllMocks())

it('the head script marks the page only where someone was signed in', () => {
  runScript()
  expect(marked()).toBe(false)
  markSignedIn(true)
  runScript()
  expect(marked()).toBe(true)
  markSignedIn(false)
  expect(marked()).toBe(false)
  expect(localStorage.getItem(SIGNED_IN_KEY)).toBeNull()
})

it('blocked storage breaks nothing', () => {
  for (const m of ['getItem', 'setItem', 'removeItem'] as const) {
    jest.spyOn(Storage.prototype, m).mockImplementation(() => { throw new Error('blocked') })
  }
  expect(() => { runScript(); markSignedIn(true); markSignedIn(false) }).not.toThrow()
  expect(marked()).toBe(false)
})

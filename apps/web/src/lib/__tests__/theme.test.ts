import { THEME_SCRIPT } from '../themeScript'

/** Each test gets a fresh copy of the module: the current choice lives in it. */
type ThemeModule = typeof import('../theme')

let deviceDark = false
let mediaListeners: Array<() => void> = []

function load(): ThemeModule {
  let mod!: ThemeModule
  jest.isolateModules(() => {
    mod = jest.requireActual('../theme') as ThemeModule
  })
  return mod
}

function setDevice(dark: boolean) {
  deviceDark = dark
  mediaListeners.forEach((l) => l())
}

const shown = () => document.documentElement.getAttribute('data-theme')

function runScript() {
  // The page runs this text from a <script> tag in its head.
  new Function(THEME_SCRIPT)()
}

beforeEach(() => {
  deviceDark = false
  mediaListeners = []
  localStorage.clear()
  document.documentElement.removeAttribute('data-theme')
  window.matchMedia = jest.fn().mockImplementation(() => ({
    get matches() { return deviceDark },
    addEventListener: (_: string, l: () => void) => mediaListeners.push(l),
    removeEventListener: (_: string, l: () => void) => { mediaListeners = mediaListeners.filter((x) => x !== l) },
  })) as unknown as typeof window.matchMedia
})

afterEach(() => jest.restoreAllMocks())

describe('the choice', () => {
  it('starts as Match my device', () => {
    expect(load().getTheme()).toBe('system')
  })

  it.each(['system', 'light', 'dark'] as const)('is kept in the browser: %s', (t) => {
    load().setTheme(t)
    expect(localStorage.getItem('pd-theme')).toBe(t)
    expect(load().getTheme()).toBe(t)
  })

  it('ignores a stored value it does not know', () => {
    localStorage.setItem('pd-theme', 'blue')
    expect(load().getTheme()).toBe('system')
  })

  it.each([
    ['light', true, 'light'],
    ['dark', false, 'dark'],
    ['system', true, 'dark'],
    ['system', false, 'light'],
  ] as const)('%s on a device set to dark=%s shows %s', (choice, dark, expected) => {
    deviceDark = dark
    load().setTheme(choice)
    expect(shown()).toBe(expected)
  })

  it('still applies, without an error, when the browser blocks storage', () => {
    jest.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('blocked') })
    jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('blocked') })
    const mod = load()
    expect(mod.getTheme()).toBe('system')
    mod.setTheme('dark')
    expect(shown()).toBe('dark')
    expect(mod.getTheme()).toBe('dark')
  })

  it('works on a browser with no matchMedia', () => {
    window.matchMedia = undefined as unknown as typeof window.matchMedia
    const mod = load()
    mod.setTheme('system')
    expect(shown()).toBe('light')
    const stop = mod.watchTheme(() => {})
    stop()
  })
})

describe('watching', () => {
  it('follows the device while matching it', () => {
    const mod = load()
    mod.setTheme('system')
    const heard = jest.fn()
    const stop = mod.watchTheme(heard)
    setDevice(true)
    expect(shown()).toBe('dark')
    expect(heard).toHaveBeenCalled()
    stop()
    setDevice(false)
    expect(shown()).toBe('dark')
  })

  it('does not follow the device after a choice', () => {
    const mod = load()
    mod.setTheme('light')
    const stop = mod.watchTheme(() => {})
    setDevice(true)
    expect(shown()).toBe('light')
    stop()
  })

  it('follows a choice made in another tab', () => {
    const mod = load()
    mod.setTheme('light')
    const heard = jest.fn()
    const stop = mod.watchTheme(heard)
    window.dispatchEvent(new StorageEvent('storage', { key: 'pd-theme', newValue: 'dark' }))
    expect(mod.getTheme()).toBe('dark')
    expect(shown()).toBe('dark')
    expect(heard).toHaveBeenCalled()
    window.dispatchEvent(new StorageEvent('storage', { key: 'other', newValue: 'light' }))
    expect(mod.getTheme()).toBe('dark')
    window.dispatchEvent(new StorageEvent('storage', { key: null, newValue: null }))
    expect(mod.getTheme()).toBe('system')
    stop()
  })

  it('tells every listener when the choice is set here', () => {
    const mod = load()
    const a = jest.fn()
    const b = jest.fn()
    const stopA = mod.watchTheme(a)
    const stopB = mod.watchTheme(b)
    mod.setTheme('dark')
    expect(a).toHaveBeenCalledTimes(1)
    expect(b).toHaveBeenCalledTimes(1)
    stopA()
    mod.setTheme('light')
    expect(a).toHaveBeenCalledTimes(1)
    expect(b).toHaveBeenCalledTimes(2)
    stopB()
  })
})

describe('the script that runs before the page is drawn', () => {
  it.each([
    ['dark', false, 'dark'],
    ['light', true, 'light'],
    ['system', true, 'dark'],
    ['system', false, 'light'],
    ['blue', true, 'dark'],
    [null, true, 'dark'],
    [null, false, 'light'],
  ] as const)('stored %s, device dark=%s: %s', (stored, dark, expected) => {
    if (stored) localStorage.setItem('pd-theme', stored)
    deviceDark = dark
    runScript()
    expect(shown()).toBe(expected)
  })

  it('follows the device when storage is blocked', () => {
    jest.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('blocked') })
    deviceDark = true
    runScript()
    expect(shown()).toBe('dark')
  })

  it('shows light with no matchMedia', () => {
    window.matchMedia = undefined as unknown as typeof window.matchMedia
    runScript()
    expect(shown()).toBe('light')
  })

  it('cannot end its own script tag', () => {
    expect(THEME_SCRIPT).not.toContain('<')
  })
})

it('knows its own values only', () => {
  const { isTheme } = load()
  expect(['system', 'light', 'dark'].every(isTheme)).toBe(true)
  expect([null, undefined, '', 'blue', 1].some(isTheme)).toBe(false)
})

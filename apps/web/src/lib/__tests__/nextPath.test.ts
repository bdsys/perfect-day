import { SECRET_PATH, goNext, safeNext } from '../nextPath'
import { navigateTo, replaceLocation } from '../navigate'

jest.mock('../navigate', () => ({ navigateTo: jest.fn(), replaceLocation: jest.fn() }))

describe('safeNext', () => {
  it.each(['/invite/abc', '/invite/abc?x=1#y'])('keeps %p', (raw) => {
    expect(safeNext(raw)).toBe(raw)
  })
  it('resolves dot segments that stay on-site', () => {
    expect(safeNext('/a/../invite/tok')).toBe('/invite/tok')
  })
  it('keeps an encoded double slash on-site, as resolved', () => {
    expect(safeNext('/%2F%2Fevil.example')).toBe('/%2F%2Fevil.example')
  })
  it.each([
    '//evil.example',
    'https://evil.example',
    '/\\evil.example',
    '/\t/evil.example',
    '/\n/evil.example',
    '/\r/evil.example',
    '/\t\\evil.example',
    '/..//evil.example',
    '/.//evil.example',
    '/a/..//evil.example',
    '/%2e%2e//evil.example',
    null,
    '',
  ])('falls back for %p', (raw) => {
    expect(safeNext(raw)).toBe('/')
  })
})

describe('SECRET_PATH (row 81)', () => {
  it.each(['/p/x', '/s/x', '/invite/x', '/confirm/x', '/reset/x', '/restore/x', '/s/abc?x=1'])('matches %p', (p) => {
    expect(SECRET_PATH.test(p)).toBe(true)
  })
  it.each(['/shared', '/settings', '/photos', '/unsubscribe', '/', '/diaries', '/p', '/sx/abc', '/diaries/restore'])('does not match %p', (p) => {
    expect(SECRET_PATH.test(p)).toBe(false)
  })
})

describe('goNext (row 81)', () => {
  const router = { push: jest.fn(), replace: jest.fn() }
  beforeEach(() => jest.clearAllMocks())

  it('uses a full page load for a secret page', () => {
    goNext('/s/abc', router)
    goNext('/invite/abc', router, true)
    expect(navigateTo).toHaveBeenCalledWith('/s/abc')
    expect(replaceLocation).toHaveBeenCalledWith('/invite/abc')
    expect(router.push).not.toHaveBeenCalled()
    expect(router.replace).not.toHaveBeenCalled()
  })

  it('uses the router otherwise', () => {
    goNext('/diaries', router)
    goNext('/photos', router, true)
    expect(router.push).toHaveBeenCalledWith('/diaries')
    expect(router.replace).toHaveBeenCalledWith('/photos')
    expect(navigateTo).not.toHaveBeenCalled()
  })
})

import { buildInfo, versionLine } from '../buildInfo'

// Row 99 (Andrew, 2026-12-06): the deployed commit and time in the footer. The deploy stamps
// them into the web image (PD_BUILD_SHA, PD_BUILD_TIME); dev builds have neither.
describe('buildInfo', () => {
  it('keeps the short commit and the time', () => {
    expect(
      buildInfo({ PD_BUILD_SHA: '7dd413fddf882491dd9736abc7ef96b305d3e9fe', PD_BUILD_TIME: '2026-12-07T00:39:43Z' }),
    ).toEqual({ sha: '7dd413f', time: '2026-12-07T00:39:43Z' })
  })

  it('is null when the image was not stamped (dev)', () => {
    expect(buildInfo({})).toBeNull()
    expect(buildInfo({ PD_BUILD_SHA: '', PD_BUILD_TIME: '' })).toBeNull()
  })

  it('refuses anything that is not a commit hash and a time', () => {
    expect(buildInfo({ PD_BUILD_SHA: '<script>', PD_BUILD_TIME: '2026-12-07T00:39:43Z' })).toBeNull()
    expect(buildInfo({ PD_BUILD_SHA: '7dd413fddf88', PD_BUILD_TIME: 'yesterday' })).toBeNull()
  })
})

describe('versionLine', () => {
  it('reads like "Version 7dd413f · 7 Dec 2026, 00:39 UTC"', () => {
    expect(versionLine({ sha: '7dd413f', time: '2026-12-07T00:39:43Z' })).toBe('Version 7dd413f · 7 Dec 2026, 00:39 UTC')
  })
})

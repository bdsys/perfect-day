import { act, render } from '@testing-library/react'
import ThemeWatcher from '../ThemeWatcher'
import { setTheme } from '@/lib/theme'

const shown = () => document.documentElement.getAttribute('data-theme')

afterEach(() => act(() => setTheme('system')))

// React drops data-theme when it has to build <html> again, which happens when something
// (a browser extension, a translator) changed the page before React started.
it('puts the theme back on the page when React starts', () => {
  act(() => setTheme('dark'))
  document.documentElement.removeAttribute('data-theme')
  render(<ThemeWatcher />)
  expect(shown()).toBe('dark')
})

it('does it before the page is drawn again, not after', () => {
  act(() => setTheme('dark'))
  document.documentElement.removeAttribute('data-theme')
  let atEffect: string | null = 'not run'
  const Probe = () => {
    // Refs are set in the same step as layout effects, after those of earlier siblings.
    return <i ref={(el) => { if (el) atEffect = shown() }} />
  }
  render(<><ThemeWatcher /><Probe /></>)
  expect(atEffect).toBe('dark')
})

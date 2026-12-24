import { render, screen } from '@testing-library/react'
import { SiteFooter } from '../SiteFooter'

// The test browser has no fetch; the footer asks /version for the deployed build (row 99).
beforeEach(() => {
  global.fetch = jest.fn().mockResolvedValue({ ok: false, json: async () => null }) as unknown as typeof fetch
})

// Row 87: a bit of fun branding on every page.
it('says where it was made and links to andrewlass.com', () => {
  render(<SiteFooter />)
  const link = screen.getByRole('link', {
    name: 'Made in Everett, Washington by curious and rambunctious people',
  })
  expect(link).toHaveAttribute('href', 'https://www.andrewlass.com')
})

// The footer is on /p/{token} and /s/{token}, whose URL is the secret: the link must
// never tell andrewlass.com which page it was clicked on.
it('the link sends no referrer and opens in a new tab safely', () => {
  render(<SiteFooter />)
  const link = screen.getByRole('link', { name: /Made in Everett/ })
  expect(link).toHaveAttribute('rel', 'noopener noreferrer')
  expect(link).toHaveAttribute('target', '_blank')
  expect(link).toHaveAttribute('referrerpolicy', 'no-referrer')
})

// Row 95: the AI page is public, so its link is there signed in or not.
it('links to What we do with AI for everyone', () => {
  render(<SiteFooter />)
  expect(screen.getByRole('link', { name: 'What we do with AI' })).toHaveAttribute('href', '/ai')
})

it('links to the privacy policy and the terms for everyone (row 35)', () => {
  render(<SiteFooter />)
  expect(screen.getByRole('link', { name: 'Privacy policy' })).toHaveAttribute('href', '/privacy')
  expect(screen.getByRole('link', { name: 'Terms of service' })).toHaveAttribute('href', '/terms')
})

it('is a footer landmark', () => {
  render(<SiteFooter />)
  expect(screen.getByRole('contentinfo')).toBeInTheDocument()
})

describe('row 99: the deployed version', () => {
  afterEach(() => {
    ;(global as { fetch?: unknown }).fetch = undefined
  })

  it('shows the version from /version', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ sha: '7dd413f', time: '2026-12-07T00:39:43Z' }),
    }) as unknown as typeof fetch
    render(<SiteFooter />)
    expect(await screen.findByText('Version 7dd413f · 7 Dec 2026, 00:39 UTC')).toBeInTheDocument()
    expect(global.fetch).toHaveBeenCalledWith('/version', { cache: 'no-store' })
  })

  it('shows nothing when the build was not stamped', async () => {
    global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => null }) as unknown as typeof fetch
    render(<SiteFooter />)
    await new Promise((r) => setTimeout(r, 0))
    expect(screen.queryByText(/^Version /)).toBeNull()
  })

  it('shows nothing when /version fails, and the footer link stays', async () => {
    global.fetch = jest.fn().mockRejectedValue(new Error('offline')) as unknown as typeof fetch
    render(<SiteFooter />)
    await new Promise((r) => setTimeout(r, 0))
    expect(screen.queryByText(/^Version /)).toBeNull()
    expect(screen.getByRole('link', { name: /Made in Everett/ })).toBeInTheDocument()
  })
})

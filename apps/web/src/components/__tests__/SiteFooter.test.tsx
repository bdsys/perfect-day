import { render, screen } from '@testing-library/react'
import { SiteFooter } from '../SiteFooter'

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
  const link = screen.getByRole('link')
  expect(link).toHaveAttribute('rel', 'noopener noreferrer')
  expect(link).toHaveAttribute('target', '_blank')
  expect(link).toHaveAttribute('referrerpolicy', 'no-referrer')
})

it('is a footer landmark', () => {
  render(<SiteFooter />)
  expect(screen.getByRole('contentinfo')).toBeInTheDocument()
})

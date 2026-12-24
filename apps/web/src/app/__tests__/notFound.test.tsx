import { render, screen } from '@testing-library/react'
import NotFound, { metadata } from '../not-found'

jest.mock('@/lib/auth-context', () => ({ useAuth: () => ({ user: null, loading: false }) }))

it('says so in plain words, with a way home', () => {
  render(<NotFound />)
  expect(screen.getByRole('heading', { level: 1, name: "We can't find that page" })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Go to the home page' })).toHaveAttribute('href', '/')
  expect(metadata.title).toBe('Page not found · Perfect Day')
})

// Saying which would tell a stranger that a diary or an entry exists.
it('never says whether the page exists', () => {
  render(<NotFound />)
  expect(screen.getByText('The link may be old or mistyped, or the page may not be shared with you.')).toBeInTheDocument()
})

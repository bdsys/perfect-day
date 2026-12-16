import { render, screen } from '@testing-library/react'
import { ContactLink } from '../ContactLink'

let mockAuth: { user: unknown; loading: boolean }
jest.mock('@/lib/auth-context', () => ({ useAuth: () => mockAuth }))

describe('ContactLink (row 111)', () => {
  it('links signed-in people to the contact form', () => {
    mockAuth = { user: { id: 'u1' }, loading: false }
    render(<ContactLink />)
    expect(screen.getByRole('link', { name: 'Contact the developers' })).toHaveAttribute('href', '/contact')
  })

  it.each([
    ['signed out', { user: null, loading: false }],
    ['still loading', { user: null, loading: true }],
  ])('shows nothing when %s', (_label, auth) => {
    mockAuth = auth
    const { container } = render(<ContactLink />)
    expect(container).toBeEmptyDOMElement()
  })
})

/** The pages without a header show the logo above their box, as /login does (Andrew, 2026-12-30). */
import { render, screen } from '@testing-library/react'
import ForgotPage from '@/app/forgot/page'
import ResetPage from '@/app/reset/[token]/page'
import ConfirmPage from '@/app/confirm/[token]/page'
import InvitePage from '@/app/invite/[token]/page'
import RestorePage from '@/app/restore/[token]/page'
import UnsubscribePage from '@/app/unsubscribe/page'
import GooglePhotosOpenPage from '@/app/google-photos/open/page'

jest.mock('next/navigation', () => ({
  useParams: () => ({ token: 't' }),
  useRouter: () => ({ push: jest.fn(), replace: jest.fn() }),
  useSearchParams: () => new URLSearchParams(),
}))
jest.mock('@/lib/auth-context', () => ({ useAuth: () => ({ user: null, loading: false }) }))
// Nothing answers: the pages stay as they are first shown.
jest.mock('@/lib/api', () => {
  const never: unknown = new Proxy(() => new Promise(() => {}), { get: () => never })
  return { ...jest.requireActual('@/lib/api'), api: never }
})

it.each([
  ['forgotten password', ForgotPage],
  ['new password', ResetPage],
  ['confirm email', ConfirmPage],
  ['invitation to a diary', InvitePage],
  ['restore an account', RestorePage],
  ['unsubscribe', UnsubscribePage],
  ['from Google Photos', GooglePhotosOpenPage],
])('the logo is at the top: %s', (_, Page) => {
  const { container } = render(<Page />)
  const logo = screen.getByRole('link', { name: 'Perfect Day' })
  expect(logo).toHaveAttribute('href', '/')
  expect(logo.querySelector('svg')).toBeInTheDocument()
  expect(container.querySelector('.container')!.firstElementChild).toBe(logo)
})

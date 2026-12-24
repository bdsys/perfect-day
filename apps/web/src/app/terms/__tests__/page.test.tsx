import { render, screen } from '@testing-library/react'
import TermsPage from '../page'
import { formatTermsDate } from '@/lib/aiPage'
import { PLANS_NOTE } from '@/lib/plans'
import { TERMS_SECTIONS, TERMS_VERSION } from '@/lib/termsPage'

jest.mock('@/components/AppHeader', () => ({
  __esModule: true,
  default: () => <header data-testid="app-header" />,
}))

const text = () => document.body.textContent!.replace(/\s+/g, ' ')

describe('Terms of service (row 35)', () => {
  beforeEach(() => {
    render(<TermsPage />)
  })

  it('shows the title, every section and the Last changed date', () => {
    expect(screen.getByRole('heading', { level: 1, name: 'Terms of service' })).toBeInTheDocument()
    for (const s of TERMS_SECTIONS) {
      expect(screen.getByRole('heading', { level: 2, name: s.question })).toBeInTheDocument()
    }
    expect(screen.getByText(`Last changed ${formatTermsDate(TERMS_VERSION)}`)).toBeInTheDocument()
  })

  it('links to the privacy policy, What we do with AI and the plans', () => {
    for (const l of screen.getAllByRole('link', { name: 'Privacy policy' })) {
      expect(l).toHaveAttribute('href', '/privacy')
    }
    expect(screen.getByRole('link', { name: 'What we do with AI' })).toHaveAttribute('href', '/ai')
    expect(screen.getByRole('link', { name: 'See the plans' })).toHaveAttribute('href', '/plans')
  })

  // Fails when paid plans start: the terms need their payment rules first.
  it('says the same about paid plans as the plans page', () => {
    expect(PLANS_NOTE).toBe('Paid plans are coming soon.')
    expect(text()).toContain('Paid plans are coming soon')
  })

  it('says whose the content is, that drafts can be wrong, and which law applies', () => {
    expect(text()).toContain('You own your entries, photos and comments.')
    expect(text()).toContain('The AI’s drafts can be wrong.')
    expect(text()).toContain('The law of Washington State, USA, applies to these terms.')
  })
})

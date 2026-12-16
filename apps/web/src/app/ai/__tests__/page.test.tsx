import { render, screen } from '@testing-library/react'
import AiPage from '../page'
import { AI_SECTIONS, AI_TERMS_VERSION, formatTermsDate } from '@/lib/aiPage'

jest.mock('@/components/AppHeader', () => ({
  __esModule: true,
  default: () => <header data-testid="app-header" />,
}))

describe('What we do with AI (row 95)', () => {
  it('shows the title, every question and the Last changed date', () => {
    render(<AiPage />)
    expect(screen.getByRole('heading', { level: 1, name: 'What we do with AI' })).toBeInTheDocument()
    for (const s of AI_SECTIONS) {
      expect(screen.getByRole('heading', { level: 2, name: s.question })).toBeInTheDocument()
    }
    expect(AI_TERMS_VERSION).toMatch(/^\d{4}-\d{2}-\d{2}$/)
    expect(screen.getByText(`Last changed ${formatTermsDate()}`)).toBeInTheDocument()
  })

  it('links to Anthropic, the GitHub repo and Contact the developers', () => {
    render(<AiPage />)
    expect(screen.getByRole('link', { name: 'Anthropic’s data use and retention' })).toHaveAttribute(
      'href',
      'https://platform.claude.com/docs/en/manage-claude/api-and-data-retention',
    )
    expect(screen.getByRole('link', { name: 'how long Anthropic keeps data' })).toHaveAttribute(
      'href',
      'https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data',
    )
    expect(screen.getByRole('link', { name: 'GitHub' })).toHaveAttribute(
      'href',
      'https://github.com/bdsys/perfect-day',
    )
    expect(screen.getByRole('link', { name: 'Contact the developers' })).toHaveAttribute('href', '/contact')
  })

  it('outside links open safely in a new tab', () => {
    render(<AiPage />)
    const gh = screen.getByRole('link', { name: 'GitHub' })
    expect(gh).toHaveAttribute('target', '_blank')
    expect(gh).toHaveAttribute('rel', 'noopener noreferrer')
  })

  it('shows list items as a list, never the "- " marker', () => {
    render(<AiPage />)
    expect(screen.getByText(/each calendar event’s title, time, place and notes/).tagName).toBe('LI')
    expect(screen.queryByText(/^- /)).not.toBeInTheDocument()
  })

  it('says photos are never sent', () => {
    render(<AiPage />)
    expect(screen.getByText(/It is never sent your photos/)).toBeInTheDocument()
  })
})

describe('formatTermsDate', () => {
  it('writes the day, month and year', () => {
    expect(formatTermsDate('2026-12-16')).toBe('16 December 2026')
    expect(formatTermsDate('2027-01-05')).toBe('5 January 2027')
  })
})

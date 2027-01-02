import { render, screen } from '@testing-library/react'
import AiPage from '../page'
import { AGREEMENT_TEXT, AI_SECTIONS, AI_TERMS_VERSION, CHANGES_URL, formatTermsDate } from '@/lib/aiPage'
import { PRIVACY_SECTIONS } from '@/lib/privacyPage'
import { TERMS_SECTIONS } from '@/lib/termsPage'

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

  it('links to Anthropic, the pull requests on GitHub and Contact the developers', () => {
    render(<AiPage />)
    expect(screen.getByRole('link', { name: 'Anthropic’s data use and retention' })).toHaveAttribute(
      'href',
      'https://platform.claude.com/docs/en/manage-claude/api-and-data-retention',
    )
    expect(screen.getByRole('link', { name: 'how long Anthropic keeps data' })).toHaveAttribute(
      'href',
      'https://privacy.claude.com/en/articles/15425996-data-retention-practices-for-covered-models',
    )
    expect(screen.getByRole('link', { name: 'GitHub' })).toHaveAttribute(
      'href',
      'https://github.com/bdsys/perfect-day/pulls?q=is%3Apr',
    )
    expect(screen.getByRole('link', { name: 'Contact the developers' })).toHaveAttribute('href', '/contact')
  })

  // Opus 5.6 is a model Anthropic keeps data for; Opus 5.5 was not.
  it('says Anthropic keeps what it is sent for at least 30 days', () => {
    render(<AiPage />)
    expect(screen.getByText(/for at least 30 days and then deletes it/)).toBeInTheDocument()
    expect(screen.queryByText(/does not keep it by default/)).not.toBeInTheDocument()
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

  it('says who will see your profile picture, before it happens (row 121)', () => {
    render(<AiPage />)
    expect(screen.getByRole('heading', { level: 2, name: 'Who can see your profile picture?' })).toBeInTheDocument()
    expect(
      screen.getByText(
        'Starting in December 2026, people you share a diary with see your profile picture next to it, and everyone in a diary sees it next to your comments there. Nobody else can. Pictures are never sent to the AI.',
      ),
    ).toBeInTheDocument()
  })

  it('links to the privacy policy (row 35)', () => {
    render(<AiPage />)
    expect(screen.getByRole('link', { name: 'privacy policy' })).toHaveAttribute('href', '/privacy')
  })

  it('says photos are never sent', () => {
    render(<AiPage />)
    expect(screen.getByText(/It is never sent your photos/)).toBeInTheDocument()
    expect(screen.getByText(/never sent.*the birth date you can add for your child/)).toBeInTheDocument()
  })
})

describe('the page says what it can and cannot promise (review, 2026-12-16)', () => {
  const text = () => document.body.textContent!.replace(/\s+/g, ' ')

  it('the checker looks for names and places, and cannot catch everything', () => {
    render(<AiPage />)
    expect(text()).toContain('looks for names and places in a draft that aren’t in those facts')
    expect(text()).toContain('It can’t catch everything, so read each draft.')
    expect(text()).not.toContain('mentions something it can’t find')
  })

  it('says who sees reactions and comments, before they exist, and that the AI never gets them (row 122)', () => {
    render(<AiPage />)
    expect(screen.getByRole('heading', { level: 2, name: 'Who can see reactions and comments?' })).toBeInTheDocument()
    expect(screen.getByText(/everyone in a diary can react to its entries and comment on them/i)).toBeInTheDocument()
    expect(screen.getByText(/never sent to the AI or to any other company/i)).toBeInTheDocument()
    expect(text()).toContain('the weekly round-up email may say how many new comments there are, never what they say.')
    expect(text()).toContain('Resend, which sends our email (see Who sends our email?).')
    expect(text()).toContain('Confirm and reset emails are sent only when you ask for them.')
    expect(screen.getByText(/can read entry text and comments/)).toBeInTheDocument()
    expect(screen.getByText(/^Entry text and comments are stored/)).toBeInTheDocument()
  })

  it('the people who run Perfect Day can read entry text', () => {
    render(<AiPage />)
    expect(text()).toContain('The people who run Perfect Day can read entry text')
  })

  it('discloses the model tested on our own computer', () => {
    render(<AiPage />)
    expect(text()).toContain('an AI model that runs on our own computer')
  })

  it('says Cloudflare decrypts traffic on the way', () => {
    render(<AiPage />)
    expect(text()).toContain('Cloudflare carries that traffic and decrypts it on the way')
  })

  it('names the weather service and what it gets, photo locations included', () => {
    render(<AiPage />)
    expect(screen.getByRole('heading', { name: 'Who else gets anything?' })).toBeInTheDocument()
    expect(text()).toContain('Open-Meteo')
    expect(text()).toContain('which can come from where a photo was taken')
    expect(text()).toContain('map coordinates, rounded to about 1 km')
  })

  it('says the names of the people invited are sent, but not of anyone who had said no', () => {
    render(<AiPage />)
    expect(text()).toContain('the names of the people invited, except anyone who had already said no;')
    expect(text()).not.toContain('names of the people on it')
  })

  it('says email addresses are never sent, even typed into an event', () => {
    render(<AiPage />)
    expect(text()).toContain('anyone’s email address, even one typed into an event')
  })
})

describe('email, before it ships (row 127)', () => {
  const text = () => document.body.textContent!.replace(/\s+/g, ' ')

  it('names Resend and Amazon SES, what they receive and how long they keep it', () => {
    render(<AiPage />)
    expect(screen.getByRole('heading', { level: 2, name: 'Who sends our email?' })).toBeInTheDocument()
    expect(text()).toContain('Resend sends our emails, and Amazon SES delivers some of them for Resend.')
    expect(text()).toContain('Never diary names, entries or photos.')
    expect(text()).toContain('Resend keeps each email for 30 days, in the US.')
    expect(text()).toContain('You can turn the weekly round-up off in Profile or from any round-up.')
    expect(text()).toContain('If a rule shares entries automatically, we email the people who can edit the diary when an entry’s 24 hours start')
    // Row 49
    expect(text()).toContain('If you delete your account, we email you the date it will be gone and a link to undo it, and again the day before, if your address is confirmed.')
  })

  it('names Grafana and page-speed measuring under who else gets anything', () => {
    render(<AiPage />)
    expect(screen.getByRole('heading', { level: 2, name: 'Who else gets anything?' })).toBeInTheDocument()
    expect(text()).toContain(
      'Grafana, a monitoring service: how long our server took to answer each page and finish each job, and whether it worked. Never your diary, your name, your email, your address or where you are.',
    )
    expect(text()).toContain(
      'Cloudflare also measures how fast pages load in your browser, without cookies, and never records the secret part of a private link.',
    )
  })

  // The consent has to name what is sent; the terms and the privacy policy share its box (row 35).
  it('the sign-up agreement names what the AI is sent, and the terms and the privacy policy', () => {
    for (const sent of ['calendar events (titles, times, places, notes and the names of the people on them)', 'the day’s weather', 'my diary’s name for my child', 'any text I’ve written']) {
      expect(AGREEMENT_TEXT).toContain(sent)
    }
    expect(AGREEMENT_TEXT).toContain('[Terms of service](/terms) and [Privacy policy](/privacy)')
  })

  it('says a deleted photo can be restored, as the privacy policy does (row 156)', () => {
    const said = AI_SECTIONS.flatMap((s) => s.answer).join(' ')
    expect(said).toContain('You can restore both until then.')
    expect(said).not.toContain('can’t bring it back')
  })

  it('the terms version is the release date', () => {
    expect(AI_TERMS_VERSION).toBe('2027-01-01')
  })

  // Andrew, 2026-12-27: no promise to say it first; the pull requests are where changes are.
  it('each page says where to see changes, and none promises to tell first', () => {
    for (const sections of [AI_SECTIONS, PRIVACY_SECTIONS, TERMS_SECTIONS]) {
      const all = sections.flatMap((s) => [s.question, ...s.answer]).join(' ')
      expect(all).toContain(`pull requests on [GitHub](${CHANGES_URL})`)
      expect(all).not.toMatch(/before (it takes|they take) effect|our promise|we tell you first/i)
    }
  })
})

describe('phone notices, before they ship', () => {
  const text = () => document.body.textContent!.replace(/\s+/g, ' ')

  it('names who delivers them, what they learn, and the off switch', () => {
    render(<AiPage />)
    expect(screen.getByRole('heading', { level: 2, name: 'Who delivers phone notices?' })).toBeInTheDocument()
    expect(text()).toContain('Apple, Google or Mozilla, only if you turn on phone notices')
    expect(text()).toContain('The company behind your browser delivers it: Apple, Google or Mozilla.')
    expect(text()).toContain('We encrypt the notice so that only your browser can read it.')
    expect(text()).toContain('never the diary’s name, the entry’s title or words, or a photo')
    expect(text()).toContain('Notices are off until you turn them on')
    expect(text()).toContain('turn them off again in Profile, under Notices')
  })
})

describe('formatTermsDate', () => {
  it('writes the day, month and year', () => {
    expect(formatTermsDate('2026-12-16')).toBe('16 December 2026')
    expect(formatTermsDate('2027-01-05')).toBe('5 January 2027')
  })
})

it('says that GIFs show by themselves, what KLIPY then sees, and where to turn that off (row 158)', () => {
  const all = AI_SECTIONS.flatMap((x) => x.answer).join(' ')
  expect(all).toContain('the internet address and browser of anyone a GIF is shown to')
  expect(all).toContain('Show GIFs automatically')
  expect(all).not.toMatch(/taps Show GIF|unless you search or tap/)
})

import { render, screen } from '@testing-library/react'
import PrivacyPage from '../page'
import { formatTermsDate } from '@/lib/aiPage'
import { PRIVACY_SECTIONS, PRIVACY_VERSION } from '@/lib/privacyPage'

jest.mock('@/components/AppHeader', () => ({
  __esModule: true,
  default: () => <header data-testid="app-header" />,
}))

const text = () => document.body.textContent!.replace(/\s+/g, ' ')

describe('Privacy policy (row 35: Google asks for it before publishing)', () => {
  beforeEach(() => {
    render(<PrivacyPage />)
  })

  it('shows the title, every section and the Last changed date', () => {
    expect(screen.getByRole('heading', { level: 1, name: 'Privacy policy' })).toBeInTheDocument()
    for (const s of PRIVACY_SECTIONS) {
      expect(screen.getByRole('heading', { level: 2, name: s.question })).toBeInTheDocument()
    }
    expect(PRIVACY_VERSION).toMatch(/^\d{4}-\d{2}-\d{2}$/)
    expect(screen.getByText(`Last changed ${formatTermsDate(PRIVACY_VERSION)}`)).toBeInTheDocument()
  })

  it('says who runs it and how to reach them, in the same tab', () => {
    expect(text()).toContain('Perfect Day is run by Andrew Lass in Everett, Washington.')
    const site = screen.getByRole('link', { name: 'Andrew Lass in Everett, Washington' })
    expect(site).toHaveAttribute('href', 'https://www.andrewlass.com')
    expect(site).toHaveAttribute('rel', 'noopener noreferrer')
    const mail = screen.getByRole('link', { name: 'pd@bdsys.net' })
    expect(mail).toHaveAttribute('href', 'mailto:pd@bdsys.net')
    expect(mail).not.toHaveAttribute('target')
  })

  // apps/api/app/services/friends.py (row 147).
  it('says what friends see of each other and who becomes one', () => {
    expect(text()).toContain('Friends see each other’s name and profile picture, and nothing else until one of you shares it.')
    expect(text()).toContain('When you accept an invitation to a diary, you and the person who keeps it become friends.')
    expect(text()).toContain('Nobody can search for people on Perfect Day.')
  })

  // apps/api/app/core/photo_crypto.py, photo_fingerprint.
  it('says that a fingerprint of each photo is kept, and why', () => {
    expect(text()).toContain('A fingerprint of each photo you upload: a code made from the picture and when and where it was taken, so that we can skip a photo you already have.')
    expect(text()).toContain('different for every account, so it can’t show who else has the same photo. It is erased with the photo.')
  })

  it('says who sees a child’s birth date', () => {
    expect(text()).toContain('Your child’s birth date, if you choose to add it.')
    expect(text()).toContain('those who can edit it are offered an entry on their birthday; only you see the birth date itself')
  })

  // Row 140: which days a family keeps can hint at its religion.
  it('says special-day choices are kept, and who sees them', () => {
    expect(text()).toContain('Which special days you turn on or off, so we suggest the right ones. Only you see this.')
  })

  // What Google expects a policy to cover: accessed, used, shared, protected, kept, deleted.
  it('says what is read from Google, and follows Limited Use', () => {
    expect(text()).toContain('read-only')
    expect(text()).toContain('only the photos you pick')
    expect(text()).toContain('including its Limited Use requirements')
    expect(text()).toContain('We don’t sell it, use it for ads, or use it to train AI models.')
  })

  it('says what the person who keeps a diary may see about the people in it', () => {
    expect(text()).toContain('The day you last looked at a diary someone shares with you.')
    // The words of lib/lastLooked.ts.
    expect(text()).toContain('“Today”, “This week”, “Earlier this month”, “Not this month” or “Not yet”')
    expect(text()).toContain('Looks from before it started don’t count.')
    expect(text()).toContain('Nobody else in the diary sees it')
    expect(text()).toContain('It is deleted when you leave the diary.')
  })

  it('names every company that receives data', () => {
    for (const name of ['Anthropic', 'Open-Meteo', 'Resend', 'Cloudflare', 'Grafana']) {
      expect(text()).toContain(name)
    }
  })

  it('covers phone notices, before they ship: what is kept, who delivers it, how it ends', () => {
    expect(text()).toContain('the address your browser gives us for sending them')
    expect(text()).toContain('It goes when you turn them off, sign out or delete your account.')
    expect(text()).toContain('Apple, Google or Mozilla, whichever makes your browser, delivers phone notices if you turn them on.')
  })

  it('says that agreeing is recorded, and when we ask again (row 133)', () => {
    expect(text()).toContain('When you agreed to our terms, this policy and the AI, and which version.')
    expect(text()).toContain('we ask you to agree again the next time you use Perfect Day')
  })

  // Andrew, 2026-12-23: the two pages point at each other.
  it('links to What we do with AI', () => {
    expect(screen.getByRole('link', { name: 'What we do with AI' })).toHaveAttribute('href', '/ai')
  })

  it('says how long data is kept and what deleting really does today', () => {
    expect(text()).toContain('Server logs are kept for 90 days.')
    expect(text()).toContain('erased 7 days after you delete it')
    // Row 49
    expect(text()).toContain('Until then you can undo it by signing in, or with the link we email you, and again the day before, if your address is confirmed.')
    expect(text()).toContain('erased 30 days after you delete it')
    // PR #252 erases these after 30 days: change the text and this line together.
    expect(text()).toContain('A deleted entry or photo is kept for 30 days, and you can restore it until then. Only you see a photo you deleted. When you delete photos that are on entries in somebody else’s diary, its owner is told how many, and from which entry. After 30 days, both are erased for good. Anything deleted before this started in December 2026 gets 30 days from that day.')
    expect(text()).toContain('within about 4 months')
    // Row 67: services/deletion_records.py keeps exactly this.
    expect(text()).toContain('we keep random ID numbers, what kind of thing it was and the dates, and nothing that was in it.')
    // Only these are recorded (migrations 0069, 0073 and 0076): the page must not promise more.
    expect(text()).toContain('When you delete your account, a diary, an entry, a photo, a comment, a reaction, a wish list, a party or a profile picture, remove a friend, take a tag off an entry, stop sharing with someone, make someone view-only, hide an entry again, turn off a link or a calendar, disconnect Google, hand over a diary or change your password, we keep')
    // Row 141: services/taken_back.py ends the restored password.
    expect(text()).toContain('neither the old nor the new one works then, and you choose another with “Forgot password”')
    expect(text()).toContain('Other changes made after that backup, such as new text, would be as they were in the backup.')
  })

  it('says whose sent photos the diary’s owner hears about (row 156)', () => {
    expect(text()).toContain('sends photos from one of its entries to a friend from outside it, the diary’s owner is told; not when they send photos they added themselves from their own photo library.')
  })

  it('says that the diary’s owner hears about deleted photos (row 156)', () => {
    expect(text()).toContain('When you delete photos that are on entries in somebody else’s diary, its owner is told how many, and from which entry.')
  })

  it('says a photo somebody saved is out of our reach', () => {
    expect(text()).toContain('People you invite can save photos to their own devices. We can’t delete those copies.')
  })

  it('says what a tag opens, who can make one and what ends it (row 148)', () => {
    expect(text()).toContain('they can open it, with its photos and all its comments')
    expect(text()).toContain('People who can edit a diary can tag their own friends in it, and the diary’s owner is told.')
    expect(text()).toContain('The entry closes for them when the tag is taken off')
    expect(text()).toContain('who is tagged, is never sent to the AI')
  })
})

it('says that GIFs show by themselves, what KLIPY then sees, and where to turn that off (row 158)', () => {
  const all = PRIVACY_SECTIONS.flatMap((x) => x.answer).join(' ')
  expect(all).toContain('the internet address and browser of anyone a GIF is shown to')
  expect(all).toContain('Show GIFs automatically')
  expect(all).not.toMatch(/taps Show GIF|unless you search or tap/)
})

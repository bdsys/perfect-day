/**
 * The public terms of service (tracker row 35: in case Google asks for them before it will
 * publish the production project). The page and its AI-reader copy (lib/agentMarkdown.ts)
 * render from here.
 *
 * Every sentence about the app must stay true of it. A change here moves TERMS_VERSION, the
 * page's "Last changed" date. When paid plans start, "Plans and payment" changes first.
 */
import { AI_PAGE_TITLE, CHANGES_URL, REPLY_EMAIL, type AiSection } from '@/lib/aiPage'

export const TERMS_VERSION = '2026-12-28'

export const TERMS_PAGE_TITLE = 'Terms of service'

/** Same form as AI_SECTIONS: plain paragraphs, `[label](url)` links, "- " list items. */
export const TERMS_SECTIONS: AiSection[] = [
  {
    question: 'Agreeing to these terms',
    answer: [
      'Perfect Day is run by [Andrew Lass in Everett, Washington](https://www.andrewlass.com). By using it, you agree to these terms. If you don’t agree, please don’t use it.',
    ],
  },
  {
    question: 'Your account',
    answer: [
      'Accounts are for adults. Keep your password to yourself, use an email address that is yours, and tell us if you think someone else is using your account.',
    ],
  },
  {
    question: 'What you add stays yours',
    answer: [
      'You own your entries, photos and comments. You allow us to store, process and show them only to run Perfect Day for you and the people you invite, as the [Privacy policy](/privacy) describes.',
    ],
  },
  {
    question: 'Other people in your diary',
    answer: [
      'You decide what to record and who can see it. Add only photos and details you have the right to share, and take care with what you share about children.',
    ],
  },
  {
    question: 'What you may not do',
    answer: [
      '- Break the law, or add anything illegal.',
      '- Harass, threaten or impersonate anyone.',
      '- Try to get into other people’s diaries or accounts.',
      '- Attack, overload or disrupt the service.',
    ],
  },
  {
    question: 'What the AI writes',
    answer: [
      `The AI’s drafts can be wrong. Read each one before you publish it: what you publish is your choice. [${AI_PAGE_TITLE}](/ai) explains how it works.`,
    ],
  },
  {
    question: 'Google and other services',
    answer: [
      'Connecting Google is your choice, and you can disconnect it at any time. Google’s own terms apply to your Google account. Parts of Perfect Day stop working if a service it depends on does.',
    ],
  },
  {
    question: 'Plans and payment',
    answer: [
      'The Free plan costs nothing. Paid plans are coming soon, and we will show you the price and terms before you pay for anything. [See the plans](/plans).',
    ],
  },
  {
    question: 'No guarantee it is always there',
    answer: [
      'Perfect Day is a small service. It can be down, change or lose data, even though we back it up every night. Keep your own copy of anything you couldn’t bear to lose. If we ever close it, we will do our best to tell you first, so you can save what is yours.',
    ],
  },
  {
    question: 'Ending it',
    answer: [
      'You can delete your account at any time. The [Privacy policy](/privacy) says what happens to your data. We may suspend or close an account that breaks these terms or puts other people at risk.',
    ],
  },
  {
    question: 'Our responsibility',
    answer: [
      'We provide Perfect Day as it is, without warranties. As far as the law allows, we are not liable for lost data or for indirect losses from using it. Nothing here takes away rights the law gives you that can’t be waived.',
      'The law of Washington State, USA, applies to these terms.',
    ],
  },
  {
    question: 'Changes and questions',
    answer: [
      `If we change these terms, the new ones appear on this page, with their date. To see what’s changing, look at the pull requests on [GitHub](${CHANGES_URL}). Questions? Write to [${REPLY_EMAIL}](mailto:${REPLY_EMAIL}).`,
    ],
  },
]

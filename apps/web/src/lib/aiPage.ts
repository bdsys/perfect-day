/**
 * The public "What we do with AI" page (tracker row 95) and the agreement every account
 * gives once (row 112). The page, its AI-reader copy (lib/agentMarkdown.ts) and the
 * agreement all render from here.
 *
 * Every claim must stay true of the code. What the AI is sent is pinned by
 * apps/api/tests/unit/test_ai_input_is_pinned.py: when that test fails, change this text
 * with it. AI_TERMS_VERSION is also the page's "Last changed" date and must equal
 * apps/api/app/core/ai_agreement.py (a test checks).
 */

export const AI_TERMS_VERSION = '2027-01-01'

export const AI_PAGE_TITLE = 'What we do with AI'

export const GITHUB_URL = 'https://github.com/bdsys/perfect-day'
/** Every pull request, merged ones too: the list of what changes (Andrew, 2026-12-27). */
export const CHANGES_URL = `${GITHUB_URL}/pulls?q=is%3Apr`
export const ANTHROPIC_DATA_URL =
  'https://platform.claude.com/docs/en/manage-claude/api-and-data-retention'
export const ANTHROPIC_RETENTION_URL =
  'https://privacy.claude.com/en/articles/15425996-data-retention-practices-for-covered-models'
export const REPLY_EMAIL = 'pd@bdsys.net'

/** The companies that receive families' data to run the AI. */
export const AI_PARTNERS: { name: string; what: string; url: string }[] = [
  {
    name: "Anthropic's Claude",
    what: 'writes the drafts and suggests the rules',
    url: ANTHROPIC_DATA_URL,
  },
]

/**
 * One question and its answer. Each paragraph is plain text; `[label](url)` is a link,
 * and a paragraph starting with "- " is a list item.
 */
export type AiSection = { question: string; answer: string[] }

export const AI_SECTIONS: AiSection[] = [
  {
    question: 'What does the AI do?',
    answer: [
      'It writes draft diary entries from your calendar events and the day’s weather. When an entry already has your own writing, it offers a new version beside your words and never replaces them.',
      'When you ask it to, it also suggests rules: which calendar events should become entries.',
      'Every entry starts as a draft, and nobody else sees it until you publish it. If you set a rule to share automatically, its entries are published without you pressing Publish: 24 hours after you add a photo, unless you stop it. Rules ask you first until you change that.',
    ],
  },
  {
    question: 'What is it sent, and what is it never sent?',
    answer: [
      'To write a draft, the AI is sent:',
      '- each calendar event’s title, time, place and notes, and the names of the people invited, except anyone who had already said no;',
      '- the day’s weather;',
      '- your diary’s name for your child, how you are related, and the tone you chose;',
      '- when the entry already has your own writing, that text and the entry’s title.',
      'To suggest rules, it is sent the titles and places of events behind entries you published.',
      'It is never sent your photos, where they were taken, anyone’s email address, even one typed into an event, the birth date you can add for your child, or Perfect Day’s own private links (invitations and photo links). Nothing of a diary is sent until the diary’s owner has agreed.',
    ],
  },
  {
    question: 'Who can see your profile picture?',
    answer: [
      'Starting in December 2026, people you share a diary with see your profile picture next to it, and everyone in a diary sees it next to your comments there. Nobody else can. Pictures are never sent to the AI.',
    ],
  },
  {
    question: 'Who can see reactions and comments?',
    answer: [
      'Starting in December 2026, everyone in a diary can react to its entries and comment on them, and react and reply to each other’s comments. Everyone in that diary sees who did, by name, and a comment shows your profile picture too. A friend who is tagged in an entry sees all of that entry’s reactions and comments, also those from before the tag, and can add their own. The entry says who is tagged. Nobody else outside the diary sees any of it. On an entry that is just for the owner and the people who can edit the diary, only they see them; if the entry is later shared with everyone in the diary, its reactions and comments are too.',
      'You can delete your own comments, and the diary’s owner can delete any. They are deleted with the entry, the diary or your account, and the replies under them go too.',
      'Reactions and comments are never sent to the AI or to any other company. A GIF in a comment comes from KLIPY, which can tell that it was shown to somebody (see Who else gets anything?). Cloudflare carries them like the rest of the site’s traffic (see below), and the weekly round-up email may say how many new comments there are, never what they say.',
    ],
  },
  {
    question: 'Who are our AI partners?',
    answer: [
      `Today we use one: Anthropic’s Claude. No other company receives your diary’s data to run the AI.`,
      `Anthropic says it does not use what we send to train its models without permission. It keeps what we send, and what the AI writes back, for at least 30 days and then deletes it. It may keep it longer if the law requires, or for up to 2 years if its safety systems flag it. Read [Anthropic’s data use and retention](${ANTHROPIC_DATA_URL}) and [how long Anthropic keeps data](${ANTHROPIC_RETENTION_URL}).`,
      'We also sometimes test an AI model that runs on our own computer: we send it the events of recently drafted entries, the same facts as above, to compare its drafts with Claude’s. That stays on our own machines, and nothing it writes is saved.',
    ],
  },
  {
    question: 'Who else gets anything?',
    answer: [
      'Not AI, but worth knowing:',
      '- Open-Meteo, a weather service: to look up the day’s weather we send it the date and the entry’s place as map coordinates, rounded to about 1 km, which can come from where a photo was taken. When you search for a place, or an event names one, we send it that place’s name to find it on the map.',
      '- Google: we read your main calendar, any other calendar you tick in a diary’s settings, and the photos you pick, from your Google account. A calendar you don’t tick is never read. An event marked private in Google never becomes an entry by itself, and isn’t sent to the AI unless you pick it or ask for a new version of its entry.',
      '- Resend, which sends our email (see Who sends our email?).',
      '- Apple, Google or Mozilla, only if you turn on phone notices (see Who delivers phone notices?).',
      '- KLIPY, which GIFs in comments come from: what you search for when you add a GIF, and the internet address and browser of anyone a GIF is shown to. Nothing from your diary. It can tell which GIF was shown, not who you are here or what the comment says. To make GIFs wait until you tap them, turn off Show GIFs automatically in Profile.',
      '- Cloudflare carries the site’s traffic (see below).',
      '- Grafana, a monitoring service: how long our server took to answer each page and finish each job, and whether it worked. Never your diary, your name, your email, your address or where you are.',
      '- Cloudflare also measures how fast pages load in your browser, without cookies, and never records the secret part of a private link.',
      'Town names for photo places are looked up on our own computer, from a public list.',
    ],
  },
  {
    question: 'Who sends our email?',
    answer: [
      'Resend sends our emails, and Amazon SES delivers some of them for Resend. They receive your email address, the subject, a link, counts and the display name of the person who keeps a diary you follow. Never diary names, entries or photos. Resend keeps each email for 30 days, in the US. You can turn the weekly round-up off in Profile or from any round-up. If a rule shares entries automatically, we email the people who can edit the diary when an entry’s 24 hours start: how many entries, how many people will see them and when, never which. You can turn that off in Profile or from that email. Confirm and reset emails are sent only when you ask for them. If you delete your account, we email you the date it will be gone and a link to undo it, and again the day before, if your address is confirmed.',
    ],
  },
  {
    question: 'Who delivers phone notices?',
    answer: [
      'Starting in December 2026, people a diary is shared with can get a notice on their phone or computer when there’s a new entry. It says there’s a new entry and who it’s from, by the name they use here, and nothing else: never the diary’s name, the entry’s title or words, or a photo.',
      'The company behind your browser delivers it: Apple, Google or Mozilla. We encrypt the notice so that only your browser can read it. The company can tell that Perfect Day sent your browser something, and when, but not what it says.',
      'Notices are off until you turn them on, and you can turn them off again in Profile, under Notices. Signing out turns them off on that phone or computer.',
    ],
  },
  {
    question: 'Does the AI make things up?',
    answer: [
      'It is told to use only the facts it is sent, and never to invent feelings, names or details.',
      'A checker looks for names and places in a draft that aren’t in those facts, and shows "Verify before publishing" with the words to check. It can’t catch everything, so read each draft.',
      'You can read every draft before anyone else can. If a rule shares automatically, you have 24 hours after adding a photo to do so. An entry with words to check waits for you, but nobody checks that the story is true, so read it when you add the photo.',
    ],
  },
  {
    question: 'What is encrypted?',
    answer: [
      '- Photos: the app encrypts each one with its own key before storing it.',
      '- Your Google connection: encrypted before it is stored.',
      '- Backups: encrypted every night.',
      '- Connections between your device and Perfect Day are encrypted. Cloudflare carries that traffic and decrypts it on the way, as it does for every site it protects.',
      'Entry text and comments are stored in our database without extra encryption by the app.',
    ],
  },
  {
    question: 'What happens to what you delete?',
    answer: [
      'Starting in December 2026, a photo you delete and an entry in your trash are erased for good 30 days after you delete them. Anything deleted before this started is kept for 30 days from that day.',
      'You can restore both until then. A deleted photo leaves your library and every entry it’s on at once, and only you see it, under “Recently deleted”.',
      'Photos you sent to someone are their own copies, and stay with them. Our encrypted backups can hold what you deleted for about 4 more months, until they expire.',
    ],
  },
  {
    question: 'Who can see a diary?',
    answer: [
      'Only you and the people you invite, and a friend you tag in an entry sees that one entry, with its photos and comments. People who can edit your diary can tag their own friends in its entries, and you are told when they do. An entry you publish just for yourselves is seen only by the diary’s owner and the people who can edit it; nobody else in the diary is told it exists. Party guests see only the invitation you send them, and photos you send by link are seen by whoever has the link.',
      'The people who run Perfect Day can read entry text and comments, because they aren’t encrypted by the app. We look at them only to fix a problem.',
    ],
  },
  {
    question: 'Where can I see what’s changing?',
    answer: [
      `Look at the pull requests on [GitHub](${CHANGES_URL}). Perfect Day is built in the open, and every change is there.`,
    ],
  },
  {
    question: 'Where is the privacy policy?',
    answer: [
      'Our [privacy policy](/privacy) says what else we collect, how long we keep it and how to delete it.',
    ],
  },
  {
    question: 'How do I reach you?',
    answer: [
      `Signed in, use [Contact the developers](/contact). We reply by email from ${REPLY_EMAIL}.`,
    ],
  },
]

/**
 * The agreement every new account gives (rows 112 and 35): the sign-up checkbox's label,
 * and the one-time screen after a Google sign-up. One box for the terms, the privacy policy
 * and the AI (Andrew, 2026-12-23). It must go on naming what the AI is sent: that is the
 * consent. `[label](url)` is a link. The account records AI_TERMS_VERSION with it, and
 * from 2026-12-23 that version covers the terms and the privacy policy too, so a change to
 * this text moves it. That asks nobody again: a change people must accept again is listed by
 * hand in apps/api/app/core/agreement.py (row 133).
 */
export const AGREEMENT_TEXT =
  'I’m an adult, and I agree to the [Terms of service](/terms) and [Privacy policy](/privacy). Perfect Day’s AI writes my draft entries and suggests rules. For that, its AI partners are sent my calendar events (titles, times, places, notes and the names of the people on them), the day’s weather, my diary’s name for my child, and any text I’ve written on an entry it drafts. They are never sent my photos, where they were taken, or anyone’s email address. You tell me about changes first, on [What we do with AI](/ai).'

/** "16 December 2026": the page's Last changed line. */
export function formatTermsDate(version: string = AI_TERMS_VERSION): string {
  const [y, m, d] = version.split('-').map(Number)
  const month = new Date(Date.UTC(y, m - 1, d)).toLocaleString('en-GB', {
    month: 'long',
    timeZone: 'UTC',
  })
  return `${d} ${month} ${y}`
}

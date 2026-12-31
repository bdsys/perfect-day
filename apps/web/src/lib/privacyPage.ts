/**
 * The public privacy policy (tracker row 35: Google asks for it before it will publish the
 * production project). The page and its AI-reader copy (lib/agentMarkdown.ts) render from
 * here. Text approved by Andrew, 2026-12-23.
 *
 * Every sentence must stay true of the code: design/08-security-privacy.md, and for what
 * deleting does, apps/api/app/workers/hard_delete.py and handover.py. What the AI is sent
 * and who else receives data is explained in lib/aiPage.ts; the two pages link to each
 * other. A change here moves PRIVACY_VERSION, the page's "Last changed" date.
 */
import { AI_PAGE_TITLE, CHANGES_URL, REPLY_EMAIL, type AiSection } from '@/lib/aiPage'

export const PRIVACY_VERSION = '2026-12-31'

export const PRIVACY_PAGE_TITLE = 'Privacy policy'

/** Google's policy, with its Limited Use requirements. */
export const GOOGLE_USER_DATA_POLICY_URL =
  'https://developers.google.com/terms/api-services-user-data-policy'

const AI_LINK = `[${AI_PAGE_TITLE}](/ai)`

/** Same form as AI_SECTIONS: plain paragraphs, `[label](url)` links, "- " list items. */
export const PRIVACY_SECTIONS: AiSection[] = [
  {
    question: 'Who we are',
    answer: [
      `Perfect Day is run by [Andrew Lass in Everett, Washington](https://www.andrewlass.com). For questions or requests about your data, write to [${REPLY_EMAIL}](mailto:${REPLY_EMAIL}).`,
    ],
  },
  {
    question: 'What we collect',
    answer: [
      '- Your name, email address and profile picture.',
      '- The entries, photos and comments you add, and messages you send us.',
      '- Your child’s birth date, if you choose to add it. People you invite to the diary see your child’s age on each entry, and those who can edit it are offered an entry on their birthday; only you see the birth date itself.',
      '- Which special days you turn on or off, so we suggest the right ones. Only you see this.',
      '- A fingerprint of each photo you upload: a code made from the picture and when and where it was taken, so that we can skip a photo you already have. It is made with a secret key and is different for every account, so it can’t show who else has the same photo. It is erased with the photo.',
      '- The email addresses of people you invite.',
      '- The day you last looked at a diary someone shares with you.',
      '- When you last opened each entry of your own diary, so we can show you which ones have new comments or reactions. Only you see this.',
      '- What guests enter on your invitations and wish lists, and the photos they send you.',
      '- If you turn on phone notices, the address your browser gives us for sending them. It goes when you turn them off, sign out or delete your account.',
      '- When you agreed to our terms, this policy and the AI, and which version. It is deleted with your account.',
      '- Server logs, which include IP addresses.',
    ],
  },
  {
    question: 'What we get from Google',
    answer: [
      'If you sign in with Google, we get your name and email address.',
      'If you connect Google, we read the events in your main calendar and in any other calendar you tick in a diary’s settings (title, time, place, notes and guests), the names of your calendars so that you can choose, and only the photos you pick. A calendar you don’t tick is never read. An event marked private in Google never becomes an entry by itself; you can still pick it yourself. Access is read-only: we never change your calendar or your photos.',
    ],
  },
  {
    question: 'How we use it',
    answer: [
      'To write draft entries, to show your diary to you and the people you invite, and an entry to a friend you tag in it, and to keep the service working. We don’t sell it, use it for ads, or use it to train AI models.',
      `Our use of information from Google follows the [Google API Services User Data Policy](${GOOGLE_USER_DATA_POLICY_URL}), including its Limited Use requirements.`,
    ],
  },
  {
    question: 'Who can see when you last looked at a diary',
    answer: [
      'Starting in December 2026, the person who keeps a diary may see roughly when you last looked at it: “Today”, “This week”, “Earlier this month”, “Not this month” or “Not yet”. Looks from before it started don’t count. They never see the time, or what you looked at.',
      'Nobody else in the diary sees it, and it is never sent to the AI or put in an email. It is deleted when you leave the diary.',
    ],
  },
  {
    question: 'Friends',
    answer: [
      'Friends see each other’s name and profile picture, and nothing else until one of you shares it. Somebody who opens your friend link and signs in sees them too.',
      'You become friends when one of you accepts the other’s link. When you accept an invitation to a diary, you and the person who keeps it become friends. When a diary gets a new owner, the people in it become that person’s friends. You can remove a friend in your profile at any time. They then can’t open the diaries you shared with them any more, unless you choose to let them keep what you’ve shared. Photos they saved stay with them.',
      'You can send a friend photos from an entry or from your photo library, a wish list or an invitation by name. Photos become their own copy at once, which can’t be taken back. When somebody else who can edit a diary sends photos from one of its entries to a friend from outside it, the diary’s owner is told; not when they send photos they added themselves from their own photo library. A wish list or an invitation opens by its link, which anyone who has it can use until you turn it off or make a new one. Removing a friend doesn’t close it, but offers to make a new link.',
      'You can tag a friend in an entry. Once the entry is published for everyone in the diary, they can open it, with its photos and all its comments, and react and comment. They see nothing else in the diary: not its name, its other entries or how old your child is. Everyone who can read the entry sees who is tagged. People who can edit a diary can tag their own friends in it, and the diary’s owner is told.',
      'Everyone who can read an entry’s comments can react to them and reply to them, and sees who did. The person who wrote the comment is told. Replies are deleted with the comment they are under, or with the account of whoever wrote that comment.',
      'You can mention somebody in a comment by typing @ and picking their name, and they are told. If you can edit the diary and pick a friend who can’t see the entry yet, that tags them in it; you are told so before you pick.',
      'The entry closes for them when the tag is taken off, which the owner, anyone who can edit, and the tagged person can do. It also closes when you remove them as a friend, unless you choose to let them keep what you’ve shared, and when they are removed from the diary or leave it. Photos they saved stay with them. The owner and anyone who can edit find who can open an entry under its title, and can close it to somebody there; the owner can do that for the whole diary on its Sharing page.',
      'Nobody can search for people on Perfect Day. Who your friends are, and who is tagged, is never sent to the AI. A name you write in an entry’s text is part of that text.',
    ],
  },
  {
    question: 'Who receives it',
    answer: [
      '- Anthropic writes drafts from your events, never your photos.',
      '- Open-Meteo gets a date and a rough location, or a place’s name, to look up the weather.',
      '- Resend sends our email.',
      '- Apple, Google or Mozilla, whichever makes your browser, delivers phone notices if you turn them on. We encrypt them, so it can’t read them.',
      '- KLIPY gets what you search for when you add a GIF, and the internet address and browser of anyone a GIF is shown to. Nothing from your diary. To make GIFs wait until you tap them, turn off Show GIFs automatically in Profile.',
      '- Cloudflare carries the site’s traffic.',
      '- Grafana gets performance measurements, never what’s in a diary.',
      `${AI_LINK} says exactly what each one gets.`,
    ],
  },
  {
    question: 'How we protect it',
    answer: [
      'Connections, photos, your Google connection and backups are encrypted. Entry text and comments are not separately encrypted in our database.',
    ],
  },
  {
    question: 'How long we keep it',
    answer: ['We keep your data until you delete it. Server logs are kept for 90 days.'],
  },
  {
    question: 'Getting a copy of it',
    answer: [
      'Under Profile, “Download my data” gives you what is yours: your diaries, comments, photos and settings. You can also do it in the 7 days before a deleted account is erased.',
      '- Your own photos are the original files. Many say where and when they were taken.',
      '- If you keep a diary, its files also hold the photos and comments that other people added to it. Their photos come without the place, the camera or the time.',
      '- You sign in again first.',
      '- We don’t keep a copy of the files. We note that you downloaded your data and when, and email you about it if your address is confirmed.',
    ],
  },
  {
    question: 'Deleting it',
    answer: [
      'You can delete entries, photos, diaries and your account in the app, or ask us by email.',
      '- An account is erased 7 days after you delete it. Until then you can undo it by signing in, or with the link we email you, and again the day before, if your address is confirmed. A diary you chose to hand to someone else stays with them, and so do your photos in other people’s diaries.',
      '- A diary is erased 30 days after you delete it.',
      '- A deleted entry or photo is kept for 30 days, and you can restore it until then. Only you see a photo you deleted. When you delete photos that are on entries in somebody else’s diary, its owner is told how many, and from which entry. After 30 days, both are erased for good. Anything deleted before this started in December 2026 gets 30 days from that day.',
      '- Deleted data leaves our backups within about 4 months.',
      '- When you delete your account, a diary, an entry, a photo, a comment, a reaction, a wish list, a party or a profile picture, remove a friend, take a tag off an entry, stop sharing with someone, make someone view-only, hide an entry again, turn off a link or a calendar, disconnect Google, hand over a diary or change your password, we keep random ID numbers, what kind of thing it was and the dates, and nothing that was in it. If we ever have to restore a backup, that list lets us do it again. If you changed your password after that backup, neither the old nor the new one works then, and you choose another with “Forgot password”. Other changes made after that backup, such as new text, would be as they were in the backup. We keep the list for as long as Perfect Day runs.',
      '- Disconnecting Google ends our access. Entries already made from your calendar stay until you delete them.',
      '- People you invite can save photos to their own devices. We can’t delete those copies.',
    ],
  },
  {
    question: 'Children',
    answer: ['Accounts are for adults. Parents decide what to record about their children.'],
  },
  {
    question: 'Changes',
    answer: [
      `To see what’s changing, look at the pull requests on [GitHub](${CHANGES_URL}).`,
      'When a change matters to families, such as a new company receiving your data, we ask you to agree again the next time you use Perfect Day.',
      'The rules for using Perfect Day are in the [Terms of service](/terms).',
    ],
  },
]

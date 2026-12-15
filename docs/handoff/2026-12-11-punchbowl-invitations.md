# What Punchbowl's invitations teach us (2026-12-11)

Andrew sent screenshots (2026-12-11) of a Punchbowl invitation's guest page. He asked: "Anything we can learn? See how they do interactive media on the letter opening sequence and animation. That would be good to add as a feature after ui overhaul." The invitation was private: the screenshots are not stored, and nothing about that party, its family or its place is written here.

Our invitations (rows 34 and 69, design `docs/superpowers/specs/2026-11-23-invitations-and-wish-lists-design.md`) are already built. The guest page is `apps/web/src/app/p/[token]/PublicInvitation.tsx`. This note compares the two pages and lists what's worth taking. The envelope opening is row 103 (Andrew's ask). The other ideas are *Claude's suggestions*; Andrew said yes to adding them on 2026-12-14, and the ones marked "Take" are row 107.

## What the Punchbowl guest page has, top to bottom

1. **The card in an envelope.** A designed card (title, date, time and place set in the art) sits in front of an open envelope with a patterned liner. On first open it plays an opening sequence; afterwards the card stays in front of the open envelope.
2. **"You responded Yes"** banner, dismissible.
3. **To-do items with a badge count**: "Send a private note" (to the host), "Gift ideas" (ticked when done).
4. **Details as plain text**: title, date, time range, venue name and street address on separate lines (the address is a link), host name and phone, then the host's message with "Read more / Read less".
5. **RSVP per person**: each attendee by name with Child or Adult, and "Change RSVP".
6. **Invitation options**: Add to Calendar, Get Directions, View Guest List, Print Invitation.
7. Footer: social links and app-store badges (their sign-up funnel).

## What ours has today

Title ("You're invited" + title), date, time, place (one free-text field), note, RSVP-by date, "No gifts, please", "N coming", the attached wish list with claiming, the RSVP form (name, Yes/No/Maybe, adult and child counts, food note, poll questions) with a private change link, and "Add your photos" once the party starts. No art, no motion, no calendar or map links. Link previews show title and date only, no image (design: chat apps fetch previews from their own servers).

## Worth taking

| Idea | Cost | Core goal (`design/00-vision.md`) | Recommendation |
|---|---|---|---|
| **Envelope opening and a designed card** (Andrew's ask) | Medium: art, motion, a theme picker | Family sees it: makes the invitation feel like a real one, which is the moment guests judge the whole product. Private: unchanged if no photos (below) | **Row 103**, after row 39 (UI pass) |
| **Add to Calendar** (`.ics` download plus a Google Calendar link) | Small: one endpoint or a client-built file from data the page already has | Less parent effort, and it closes our own loop: a guest who uses Perfect Day gets the party into their calendar, so their diary's calendar scan drafts the entry ("went to a birthday party") with no typing | Take; the cheapest and most on-mission idea here |
| **Get Directions** (maps link from the address) | Small. Best with venue name and address as two fields instead of one `place` text | Less guest effort | Take, with the field split |
| **"What's next" checklist after RSVP** (RSVP ✓, see the wish list / claim a gift, add to calendar, then "add your photos" on the day) | Small: UI over things we already have | Brings guests back for photos, which serves "family sees it" (pictures the parent couldn't take) | Take, in the UI pass |
| **Read more / Read less** on a long note | Tiny | — | Take, in the UI pass |
| **"You answered Yes"** confirmation at the top of the page | Tiny | — | Take, in the UI pass |
| **A message to the host** ("Send a private note") | Small, but a new free-text field from strangers to the parent | Neutral | Ask Andrew; the food note covers most of it today |
| **RSVP by named person, Child/Adult** | Medium; collects children's names from strangers | Costs privacy (more data about other people's children) for little gain over counts | Don't, unless Andrew wants it |
| **View Guest List** | — | Costs privacy: our design forbids guests seeing other guests | Don't (a deliberate difference) |
| **Host phone on the page** | — | Costs privacy | Don't by default; the parent can type it in the note |
| **Print Invitation** | Small (print stylesheet) | — | Later, if asked |
| **App-store badges / sign-up pitch** | — | Our growth funnel, but no mobile app yet (`design/11-mobile-app.md`) | Later: a quiet "keep a diary like this" line after the party, once the mobile app exists |

## The envelope opening (row 103), notes for its design

What Punchbowl does, from the screenshots and the usual pattern of such pages: a closed envelope, a tap (or a short pause), the flap swings open, the card slides up out of the envelope and settles in front of it, then the details scroll below.

Notes to start the design from *(Claude's, for Andrew to decide)*:

- **Motion.** CSS 3D transforms only, no animation library: the flap turns about its top edge (`transform-origin: top`, `rotateX`), the card translates up and scales to fit, the envelope stays behind it. Transform and opacity only, so it stays smooth on an old phone. About 2 seconds; a tap skips to the end.
- **Plays once per guest.** The browser remembers it, the way it remembers an RSVP (`pd-rsvps` in localStorage); a return visit opens on the finished card. `prefers-reduced-motion` shows the finished card with no motion (the app already honours it, `globals.css`).
- **The card's words are real text, not baked into an image**, laid over the art: screen readers, translation and the time zone keep working, and an edit to the invitation shows at once. Server-rendered in its final position, so the page reads fine before scripts load.
- **Art is ours, not licensed characters.** Punchbowl offers licensed character art; we draw or commission a small set of original themes (balloons, dinosaurs, space, garden, winter holidays), each a palette, an envelope liner pattern and a card illustration. The parent picks one when making the invitation; a sensible default so it costs no extra step.
- **No child photos on the card.** The design's anti-goal: "Children's photos visible to anyone holding a forwarded link". A photo of the birthday child on the card is the obvious request; it needs Andrew's explicit decision before it's offered.
- **Link previews.** Today: title and date, no image. A theme's art with no words on it carries nothing personal and would make the preview look like an invitation. Changing it needs Andrew's OK (the design chose no image).
- **Reuse.** The same piece can open a wish list (a gift box) and "Ask for photos".
- **After row 39** (UI pass): the card and envelope should use the colours and type the UI pass settles, and `GuestTheme` (light/dark for guests) has to look right on both.
- **Core goal.** Family sees it: an invitation guests enjoy opening. Less parent effort: one theme pick, with a default. Private: unchanged while no photos are on the card. True: unchanged, nothing is AI-written.

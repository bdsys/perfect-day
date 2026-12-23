# Photos added later are news to the family

Status: **built 2026-12-22 in an autonomous run; Andrew has not reviewed it.**

"Andrew" marks what he decided earlier, with the document that says so. "Call" marks what Claude chose and Andrew can change.

## Why

The core goal (`design/00-vision.md`) is that the family sees what the child does. Photos often arrive after the story: a guest sends theirs two days later, or the parent gets round to the camera roll at the weekend. Today the family is never told. "New" in the Feed (row 121) depends only on when an entry was published, so four photos added to an entry Grandma has read stay unseen unless she happens to scroll back.

## Goals

1. When photos are added to a published entry a family member has already seen, that entry is new to them again. Its card says **"4 new photos"** where it would say "New", the header's counter goes up by one, and the diary's card says "4 new photos".
2. **One notice, not four** (call). Everything added to one entry since the person last looked is one piece of news with one number, whether it came in one go or in several. Nothing has to guess when a "sitting" ends. The cost: someone who looks halfway through an upload sees "2 new photos" then and "2 new photos" later, which is true both times.
3. **The entry comes back to the top of the Feed** (call). The Feed is ordered by the latest news: published, or photos added since. Otherwise the counter would say 1 and the photos would be three pages down. This changes a call from row 121 ("most recently published first"), not a decision of Andrew's.
4. Seeing it clears it, the same way as today: opening the Feed clears everything, opening one diary clears that diary.
5. Not new:
   - to the person who added them, also when an editor adds a guest's photo that then belongs to the diary's owner;
   - after 7 days, or before the person's last look (Andrew's "within reason" rule, `2026-12-18-feed-and-comments-design.md`);
   - once removed from the entry or deleted: the number goes down, and at zero the notice and the place at the top go too;
   - when the entry itself is new to the person: then all of it is new, and the card says "New";
   - photos the entry was published with, and photos added before this release. Nothing old looks new on release day.

## Non-goals

- A line in the bell. The bell is for what people say to each other (row 122).
- Telling the diary's owner about photos an editor added. The Feed holds other people's diaries only (Andrew, row 121).
- Marking which photos in the card are the new ones, or email or phone notices.
- News for edited text, titles or dates.

## Anti-goals

- A notice per photo.
- A viewer learning that a draft exists, or who added a photo.
- The weekly email saying "new entry" about an entry someone has read.

## Constraints

- Published entries only, for editors too, with the same access rules as the rest of the Feed, checked when it is read. An entry taken back to a draft takes its notice with it; published again, it is simply new.
- A fixed number of queries, however many diaries, entries or photos.
- Who added a photo is stored and never sent to anyone.
- **Deleting:** both columns live on the photo's link to its entry, so they go with the entry, the diary and the photo. When the account of whoever added it goes, their id is emptied and the photo stays, as with who published an entry.

## Approaches

**How "added later" is known**
- **Two columns on `entry_photos`, `added_at` and `added_by_user_id`: chosen** (migration 0056). Removed photos stop counting by themselves, and the 7 days, the last look and the person's own photos are read the same way as for entries. Every way of adding a photo fills them, a future one included, because `added_at` is filled by the model.
- A "last changed" time on the entry. One column and a simpler Feed query, but no number to show, and it has to be worked out again on every removal.
- A row per person per notice. Rejected for the same reasons as for the bell in row 122.

`photos.created_at` can't stand in: a photo can sit in the library for months before it is added. Nor can `photos.user_id`: a guest's photo belongs to the diary's owner, whoever adds it.

**How the Feed is ordered**
- **Worked out when it is read, from the photos' times: chosen.** The index on publish time no longer gives the order, so every published entry in the shared diaries is looked at for each page. That is fine for families' diaries (hundreds to a few thousand entries). If a Feed ever gets slow, store the time on the entry.
- Keep the publish order and pin entries with new photos on top. They would jump back down as soon as they were seen.

**The weekly round-up email: left out on purpose** (call). It shares the Feed's rule for new entries, so this could have crept in. It stays out because:
- Andrew decided what it counts: "Family's round-up counts only entries they haven't seen yet" (`2026-12-20-email-design.md`), and someone who keeps up gets no email that week. Counting late photos would email people about entries they have read.
- An entry they haven't seen already has all its photos counted, late ones included. Only photos added to an entry they have read, or one older than a week, are missing.

The question for Andrew: should Sunday's email also say "4 new photos" for entries someone has already read? Recommendation: not yet. See first whether the Feed alone brings people back.

## Weighed against the core goal

- **Family sees it:** the gain. Photos that came late get seen.
- **Less parent effort:** nothing to do and no setting.
- **Private:** the same people see the same photos. Nothing about drafts, and not who added what.
- **True:** the card says what happened, "4 new photos", and never calls an old entry new on the diaries page.

## Promise to families

**Not touched.** Nothing goes to a third party or the AI, and nobody sees a photo they couldn't see before. Perfect Day now records when a photo was added to an entry and by whom, for this alone.

## How we'll know it works

- Four photos added one at a time to an entry from two months ago: the counter goes up by one, the card is on top and says "4 new photos", the diary says "4 new photos" and not "new entry". Opening the Feed clears it.
- The person who added them sees nothing new. Neither does the owner, nor a stranger.
- Removing two of them makes it "2 new photos"; removing all ends it.
- After the migration, before anyone adds a photo, nobody's counter has moved.
- The Feed, the header and the diaries page run the same number of queries for one diary and for five.
- The Sunday email is unchanged.

Tests: `apps/api/tests/integration/test_late_photos.py`, `test_migration_0056.py`, step 5 of `apps/web/e2e/feed.spec.ts`.

## Docs to change once it works in production

`design/02-data-model.md` (the two columns), `design/03-api-surface.md` (`new_photo_counts`, `new_photo_entries`, `new_photos`, the Feed's order), and the order line in `2026-12-18-feed-and-comments-design.md`.

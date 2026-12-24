# One photo inbox (tracker row 126)

Status: **built from Andrew's decision of 2026-12-20; the details are calls he can change.**

"Andrew" marks what he decided. "Call" marks what Claude filled in.

## Why

Two pages held "photos someone gave you, waiting to be filed", and Andrew asked how they differed (row 92):

- **Photos from guests** (`/diaries/<id>/guest-photos`): sent by people with no account, through an invitation or an "Ask for photos" link, for one diary.
- **Photos sent to you** (`/shared`): sent by another Perfect Day parent with "Send photos", for the account.

A parent should not have to know which kind of photo they are looking for. Andrew: "I like one" (2026-12-20, rows 92 and 126).

## Goals

1. **One page, one list** (Andrew: one inbox). It is called **Photo inbox** (call), at `/photo-inbox`, in the account menu where "Photos sent to you" was. Newest first.
2. **Every photo says who sent it.** "From Aunt Jo". A guest's photo also says which diary it is for and how it came ("For Emma's diary", "Invitation: Pool party"). Another parent's photo is for the account, so it says "Sent to you" (call).
3. **Every photo says how long it has.** The two kinds keep their own rules:

   | | A guest's photo | A photo another parent sent |
   |---|---|---|
   | Who sees it | the diary's owner and its editors | the account that opened the link |
   | How long it waits | 30 days, then it is deleted | until it is added or deleted |
   | What the card says | "Deleted Thu 14 Jan unless you add it" | "Stays here until you add or delete it" |
   | Room | 20 per sender, 200 per link, 500 waiting per diary | 20 per link, 500 in the box |
   | Filing | into its own diary: pick the day, then an entry or a new one | pick a diary you can edit, then the day and entry |

   The week is the life of the **links**, for both kinds, not of the photos. Nothing here changes any of these rules.
4. **One count** (Andrew: one badge). The number of photos ready to file, both kinds together, on the account picture in the header and beside "Photo inbox" in its menu. "9+" above 9, as for the Feed and the bell (call). It goes down as photos are added or deleted, not when they are looked at (call): guest photos disappear after 30 days, so a number that cleared itself could let some go unseen. Photos still being prepared aren't counted.
5. **Filing works as today.** Same buttons, same steps, same plan limits.
6. **The banner on a diary stays** (call), here and on the Diaries page, and opens the inbox showing only that diary's photos, with "Show all photos" to widen it. The diary page's "Photos from guests" button goes (call): the banner is there whenever photos wait, and the menu is there always. An invitation's "3 photos from guests" link opens the same filtered inbox.
7. **Old addresses work.** `/shared` goes to `/photo-inbox`, `/diaries/<id>/guest-photos` to `/photo-inbox?diary=<id>`. A link sent with "Send photos" (`/s/<token>`) is unchanged and lands in the inbox.

## Non-goals

- Changing how long photos wait, how many fit, or who may send them.
- Filing several photos at once, or suggesting a diary for a sent photo.
- Email or phone alerts for new photos.
- Restyling (rows 39 and 96).

## Anti-goals

- **A viewer learning that guest photos exist:** not a photo, a sender's name, or a number.
- One account's photos, names or counts reaching another.
- A guest's photo entering a diary, or a sent photo going away, without a person choosing it.
- A second list of who may review guest photos that could drift from the first.

## Constraints

- **Access is worked out on every read** from who owns or edits which diary now. An editor of a diary whose owner left Family acts as a viewer and sees none of its guest photos. Removing someone, or deleting the diary, takes effect on their next read.
- The count follows exactly the rule of the list.
- Pictures keep their own checks: a guest's through `/v1/guest-photos/{id}/image` (owner or acting editor of that diary), a sent one through `/v1/photos/{id}` (its account only).
- A fixed number of queries, however many diaries or photos: the count is asked for with every page's header.
- The home server makes each thumbnail on request, so the page shows 30 photos and then "Show more" (call).
- Phone first: 360 px, light and dark.

## Approaches

- **Read both tables and merge them: chosen (call).** `GET /v1/photo-inbox` merges `guest_photos` (diaries the caller manages) with `received_photos` (the caller's). Nothing stored, no migration, nothing new to clean up on a deletion, and each kind keeps its own rules, pictures and filing endpoints.
- **One table for both.** Tidier on paper, but the two kinds have different owners (a diary, an account), encryption keys and lifetimes, so it means moving children's photos between keys for no gain anyone sees.
- **Merge in the browser.** Keep the two endpoints and call one per diary. One request per diary, and the count would need its own rule.

`GET /v1/photo-inbox?diary_id=` gives one diary's guest photos: 403 to a viewer and 404 to a stranger, like the diary itself. The count is `waiting_photos` in `GET /v1/feed/summary`, the header's one call. The older list endpoints (`GET /v1/received-photos`, `GET /v1/diaries/{id}/guest-photos`) stay for now, so a tab left open during a deploy keeps working.

**Room for a third kind.** Andrew has since approved (2026-12-22) family offering their own photos of a day, for the parent to accept, arriving in this inbox. Not built here. Each photo in the answer names its `kind`, and a new kind is: its own row type in `services/photo_inbox.py`, one more line in the list and in the count, and its own card on the page. Access stays the kind's own rule, and accepting and declining its own endpoints.

## Weighed against the core goal

- **Less parent effort:** the gain. One place to look, one number.
- **Family sees it:** not directly; photos that are found get filed.
- **Private:** neutral. Nobody sees anything they could not see before. The new risk is a mix-up between accounts in a merged list, which is what the tests go for first.
- **True:** not touched.

## Promise to families

**Doesn't touch it.** No new data, no new viewer, no third party, nothing to the AI.

## How we'll know it works

- A guest's photo and another parent's sent photo are both in the one inbox, with the sender and, for the guest's, the diary. The count says 2.
- Filing each works as before, and the count goes down with each.
- A viewer of the diary sees no guest photo and no count for it, and gets a 403 for the diary's filtered inbox. A stranger gets a 404.
- An editor sees the guest photos of diaries they edit, and never the owner's sent photos; the owner never sees the editor's.
- `/shared` and `/diaries/<id>/guest-photos` land in the right place, signed in or not.

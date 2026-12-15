# Send photos to another parent (tracker row 72)

Andrew agreed each decision below in conversation on 2026-12-04. Lines marked *(my call)* are mine; Andrew read the playback that listed them and said "nothing, continue".

## Why

Andrew's story (2026-11-23): Amelia made a friend at someone else's party, and he wants to give the friend's parent the photos he took. Today Perfect Day only brings photos *in* ("Ask for photos", row 69). This is the reverse.

Andrew named a second goal while designing it (2026-12-04): **bring other parents onto Perfect Day.** A photo the other parent gets should live in *their own* Perfect Day account. A link that works without signing in would make Perfect Day "just a facilitator". Build the piece as a general share that later uses can sit on:
- a party's guests, through invitations;
- venues booking parties (row 85, an idea).

## What the people see

**The sender** (the diary's owner, or an editor) *(my call: the same people who can "Ask for photos")*:
- On an entry, taps **Send photos**, ticks up to 20 of the entry's photos *(my call)*, and gets a link to copy and text. The app sends no email: there is no email sending yet (row 49).
- The link works for **one person** and for **a week**. The sender can turn it off at any time.
- In the entry's list of sent links, a link shows "Not opened yet", then **"Opened by Jane Smith on 5 Dec"**. That name is the recipient's display name.

**The recipient:**
- Opening the link signed out shows only: **"Andrew sent you 3 photos. To see them, please sign in. We keep children's photos private."** Under that are **Sign in** and **Create an account**, which come back to the link afterwards (the `?next=` pattern of `/invite/[token]`). No photo, thumbnail, entry text, diary name or place appears before signing in. *(My call: the sender's display name and the count are shown, as on the other link-only pages.)*
- Signed in, the **first account to open the link gets the photos**. They go straight into **Shared with you** on that account, with no extra "keep" tap *(my call)*, and the page shows them there.
- After that, the link shows only "These photos were already opened", to anyone. The same goes for an expired or turned-off link: "This link isn't working any more."
- The sender opening their own link sees "This is your link. Send it to the person you want to have these photos." It does not claim it.
- **Shared with you** is a page on the account (in the Account menu). It works with no diary at all. Each photo shows who sent it and when, and can be:
  - downloaded (the full re-made copy);
  - deleted;
  - **added to a diary** the person can edit. This reuses the waiting pile's add step: pick the entry for the photo's day, or a new entry for that day. Adding counts against the plan's photos per entry, as guest photos do.

## Decisions (Andrew, 2026-12-04)

1. **Sign in first.** Nothing is shown before signing in, and the page says it is for privacy.
2. **One person per link.** The first account to open it gets the photos. Groups come later, through invitations (a party's RSVP list is a known group).
3. **The recipient's own copy.** Deleting the sender's photo, entry or diary later doesn't remove it. Turning the link off after it was opened doesn't either.
4. **Kept photos land in "Shared with you"**, outside any diary. From there they can be added to a diary.

## Privacy (vision point 3)

The share link joins the link-only pages in `design/00-vision.md` point 3. This build writes that, and the second goal, into the vision page. What keeps it private:
- **Before sign-in:** the page shows the sender's display name and a count, nothing else. It is `noindex` with the link-only pages' headers (`middleware/public_headers.py`). The token is long, random and stored as a hash, through the existing `public_links` table with a new `kind` `photo_share`.
- **One account only:** a forwarded link is useless once it has been opened.
- **The copy is re-made:** decoded, turned upright and saved without EXIF, XMP or GPS, as guest photos are (`reencode_guest_photo`). It is encrypted with its own key, and has no `lat`/`lon`. `taken_at` is kept, to suggest the right entry later.
- **Logs** carry ids and counts only, never names, file names or text (row 78).
- **The link stops working** when any of these happens:
  - it is opened;
  - a week has passed since it was made;
  - the sender turns it off;
  - the photos' diary is deleted;
  - the diary owner's account is being deleted or is blocked (the rule of the other public links, `public_links.resolve_link`);
  - the entry is deleted *(my call, from the builder check)*;
  - the person who sent it can no longer send. Their own account is being deleted or is blocked, they are no longer an editor of the diary, or the owner is no longer on a plan that lets editors see the diary's photos (`_readable_photo` in `routers/v1/photos.py`). This is checked when the link is opened, not only when the role changes *(my call, from the builder check)*.

## How it is built *(my call; Andrew handed the how to me)*

- **`photo_shares`** table:
  - `id`, `diary_id` (cascade), `entry_id` (set null);
  - `created_by_user_id` (set null);
  - `expires_at` (created + 7 days);
  - `claimed_by_user_id` (set null), `claimed_at`;
  - `revoked_at` comes from its `public_links` row.
- **`photo_share_items`** table: `share_id`, `photo_id` (set null), `position`. The sender's photos are referenced, not copied, until the link is opened.
- **Claim:** `POST /v1/shares/{token}/claim` (signed in).
  - It locks the share row (`FOR UPDATE`) and checks that the link is active and not yet claimed, so two accounts opening at once cannot both get it.
  - It sets `claimed_by_user_id` and `claimed_at`, then queues one Celery job per photo. The job decrypts the sender's photo, re-makes it, and stores a new `Photo` row owned by the recipient (`source = 'shared'`, a new `ck_photos_source` value).
  - **What goes is decided when the link is opened** *(my call, from the builder check)*: a ticked photo goes only if it is still on that entry and not deleted. Photo and entry deletes are soft and taking a photo off an entry only removes its `entry_photos` row, so `ON DELETE SET NULL` never fires for these. The claim checks for them explicitly. If some were removed, the page says how many arrived ("2 of 3 photos; the sender removed one"). If none are left, nothing is claimed and the link says "These photos aren't available any more."
  - The re-encodes run one at a time across workers, under the guest-photo Redis lock, because the NUC is small.
- **`received_photos`** table (the Shared-with-you box):
  - `id`, `user_id` (cascade), `photo_id` (cascade), `share_id` (set null);
  - `from_name` (the sender's display name at claim time), `received_at`;
  - `status` (`processing` | `ready` | `failed`).
  - **Adding a photo to a diary** works like the waiting pile's add (`guest_photos.add_to_entry`) *(my call, from the builder check)*. It makes the diary's own copy, owned by the diary's owner, and links it through `entry_photos` (`diary_photos` is deprecated). Then it removes the `received_photos` row and the recipient's copy. The diary keeps the photo if the recipient later leaves it or deletes their account, as with guest photos.
  - **Photos in Shared with you are not in the photo library** (`GET /v1/photos`), so they can't be attached to an entry by any path other than "add".
  - `received_photos.photo_id` is null while the photo is still being made, and the row points back to its share item.
- **Limits** *(my call; Andrew to confirm, as with photo requests)*. They are counted against the diary owner's plan, across the owner's diaries, as "Ask for photos" does (`routers/v1/photo_requests.py`):
  - **Open share links at once:** Free 3, Plus 20, Family 20 (a new `LimitSource` `"photo_share"` and a `COMPETITION.md` row). Sending is how other parents find Perfect Day, so Free is not kept to 1.
  - **Waiting in one account's Shared-with-you box:** at most 500 photos. Past that, a claim is refused with "Your Shared with you box is full. Add or delete some photos first."
  - **Per link:** 20 photos.
- **Account deletion:**
  - The recipient's copies go with their account (`photos.user_id` cascades).
  - Shares a user created go with the diary.
  - An open link stops when its sender's account is being deleted.
- **The web:**
  - the page `/s/[token]` (signed-out and signed-in states);
  - "Send photos" on the entry page (owner and editors), with the sent links and their status;
  - the "Shared with you" page in the Account menu.

## Goals, non-goals, anti-goals

- **Goals:** one other parent gets the photos you choose, in their own account, with as little effort as texting them. The first visit is a reason to sign up.
- **Non-goals (this build):**
  - sending to a group;
  - emailing or pushing the link;
  - sending entry text, places or the diary itself;
  - the recipient replying with photos (that is "Ask for photos");
  - venue bookings (row 85).
- **Anti-goals:**
  - any photo visible without signing in;
  - a link that keeps working for a second account;
  - location data leaving with a photo;
  - the sender's later deletion silently removing the recipient's copy (Andrew chose "their own copy").

## Approaches

- **Who can open (chosen: one person, sign in first).**
  - Rejected: anyone with the link, for a week; this is "anyone with the link" behind an account step.
  - Rejected: the sender approves each person; it adds work for the parent (vision point 1).
- **What the link shows before sign-in (chosen: name and count only).**
  - Rejected: full photos for a week; they could be screenshotted without joining, which works against the goal.
  - Rejected: small previews; small copies of children's photos on an open page.
- **Where kept photos go (chosen: Shared with you).**
  - Rejected: straight into the recipient's diary waiting pile; a brand-new account has no diary, so it would have to make one before keeping anything.
- **When the copy is made (chosen: when the link is opened).**
  - Rejected: copying when the link is made; it costs storage and CPU for links nobody opens, and makes copies of children's photos that no one has claimed yet.

## Weighed against the core goal

- **Less parent effort (1):** about as quick as texting photos. The recipient's sign-in is their effort, not the parent's.
- **Family sees it (2):** not directly. It serves the second goal, other parents joining.
- **Private (3):** nothing before sign-in, one account, no location data, and a week-long link that the sender can turn off. The cost: once opened, the copy is the other parent's, and the sender can't take it back. That is Andrew's choice, and the same as texting a photo.
- **True (4):** unaffected.

## Before real parents get a link

**Google sign-in may still be for test users only** (from a side check, 2026-12-04). Tracker row 35 mentions the Google project's test-user list and 100-user cap. While its publishing status is "Testing", only listed people can sign in with Google, and anyone else sees "Access blocked". Email sign-up still works. So:
- The link page offers "Create an account" (email) as plainly as Google.
- Andrew checks the publishing status (Google Cloud console → Google Auth Platform → Audience, or "OAuth consent screen" in older consoles) before sending a real link.
- The phone check below includes an email sign-up.

**Later finding (2026-12-14):** Google's page says the opposite for sign-in alone: apps that only ask for name, email and profile, or use Sign in with Google, need no test-user list, show no warning and do not expire (<https://support.google.com/cloud/answer/15549945>, "Testing"). Not yet tried with an account outside the list. Moot once production's own project is published (row 35, `deploy/google-production-project.md`).

## How we'll know it works (phone check for Andrew)

1. On an entry, send 2 photos and copy the link.
2. Open it in a private window: you see your name, "2 photos", and the sign-in message, and no pictures.
3. Create a second account through the link **with email**: the photos appear in Shared with you. Download one and check it has no location.
4. Open the link again from a third account: "already opened".
5. On the entry, the link shows "Opened by …".
6. From the second account, add one photo to a new diary's entry.

## Builder check (2026-12-04)

A fresh reader checked the design against the code. It raised three questions, settled above as my calls:
- what goes when photos or the entry change before the link is opened;
- whose account and role stop an editor's link;
- who owns a photo added to someone else's diary.

It also confirmed some points from the code:
- the plan count follows "Ask for photos";
- `diary_photos` is deprecated;
- sign-in returns to the link through `lib/nextPath.ts`, including with Google;
- `reencode_guest_photo` handles the sender's originals, with the JPEG display copy as a fallback if it refuses one.

## Left to the builder

- The exact copy on the sent-links list and the Shared-with-you page.
- Pagination of Shared with you.
- The job's retry and failure handling, following `workers/guest_photos.py`.
- Whether a failed photo shows a retry.
- Index choices.

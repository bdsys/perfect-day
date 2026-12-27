# Save a photo to your phone

Status: **approved by Andrew 2026-12-22** (the feature). "Call" marks what Claude filled in and Andrew can change.

## Why

The core goal (`design/00-vision.md`): the family sees the diary without extra work for the parent. When Grandma likes a picture she wants it on her own phone. Today she can press and hold the picture, which few people know, or ask the parent to send it: a chore for the parent, usually through an app that is less private than this one.

## Goals

1. A **Save** button in the full-screen photo view, for everyone who may see the photo, viewers included (Andrew).
2. **iPhone and iPad:** Save opens the share sheet holding the picture, where "Save Image" puts it in Photos. A download there lands in the Files app, where few people look.
3. **Everywhere else, Android included, Save downloads** (call). Android's share sheet is a list of apps to send to; a downloaded picture shows up in the phone's gallery, in Download.
4. **The saved file is clean for everyone, the owner included** (call). No location, no camera, no time of day, no caption, whatever the original held.
   - Why the owner too: they already have the original on the phone that took it. A copy saved from the diary is the one that gets sent on, and it should be safe to send. One rule is also easier to trust than two.
   - It costs the owner nothing visible: same size, and a JPEG keeps its quality. The stored original is untouched.
5. **Full size, and a file every device opens.** A HEIC photo is saved as a JPEG. Other types stay what they are.
6. **A neutral name:** `photo-2026-12-20.jpg`, from the day the entry is about (on the Photos page, the day the photo was taken). Never the child's, the diary's or the entry's name.
7. The owner is told, where they invite people: **"People you invite can save your photos, and a saved copy can't be taken back."**

## Non-goals

- Saving several photos at once, an album, or a whole entry.
- A setting to turn saving off. Anyone who can see a picture can keep it (a screenshot is enough), so a switch would promise something we can't do.
- Telling the owner who saved what.
- "Photos sent to you": it has its own Download, and row 126 (#243) is rebuilding that page.

## Anti-goals

- A saved copy telling a view-only person something the app hides from them: above all, where it was taken.
- A Save button on the link-only pages for guests.
- Anything new kept on our server or in the browser.

## Constraints

- The server decides who may save, with the same check as for viewing, on every save. Leaving a diary, unpublishing or deleting stops it at once; a copy already saved stays with whoever saved it.
- The answer says `private, no-store`: no browser or proxy keeps it.
- The server is small. The clean copy is made when Save is tapped, never when a photo is opened, and it takes a turn with the other picture work (`DECODE_SLOTS`).
- iPhone only opens the share sheet right after a tap. On a slow connection the picture can arrive too late, so the button keeps it and says "Ready. Tap Save again."
- iPhone's share sheet is given the file alone: no title, text or link.

## Approaches

**Which bytes to save.** What the API sends today, found by reading the code and pinned by tests:

| | Uploader | Anyone else |
|---|---|---|
| `full` (what the full-screen view shows), JPEG | the file as uploaded, **with location and camera** (since 2026-12-24 re-saved like everyone's: Andrew) | re-saved: no location or camera |
| `full`, HEIC | our JPEG copy, clean | the same |
| `original` | the file as uploaded, with everything | re-saved, clean; a HEIC stays HEIC |
| `screen`, `thumb` | small, clean | small, clean |

- A. Save what is already on screen. Instant, but the uploader's file would carry the address, including an editor's own photos, and a HEIC without its JPEG copy would be saved as HEIC.
- **B. A separate address that always answers with the clean copy: chosen.** `GET /v1/photos/{id}/copy`. One rule, tested in one place, and it can't change by accident when the viewing sizes do.

**Knowing it is an iPhone** (call). Nothing tells a page whether a share sheet can save to Photos, so this reads the browser's name for itself, the one place the app does. If it guesses wrong, the picture is downloaded, or the share sheet opens; neither loses anything.

## Weighed against the core goal

- **Less effort:** serves it. The family stops asking for pictures.
- **The family sees it:** serves it.
- **Private and deliberate:** a small cost. Saving was possible before, but a button makes it ordinary. In return the saved copy is clean, the owner is told before inviting, and only invited people have the button.
- **True:** not touched.

## Promise to families

**Touches it lightly.** Nobody new sees anything, nothing goes to a third party or the AI, so no off switch is needed and `/ai` does not change. Deleting a photo can't reach a copy somebody saved, so `/privacy` says so under "Deleting it", and its date moves on the day this ships.

## How we'll know it works

- A test reads the saved bytes, for the uploader, the owner, an editor and a viewer, for JPEG, HEIC with and without its JPEG copy, PNG, WebP and AVIF that really carry a location: none left, no camera name, right way up, full size.
- Someone outside the diary, a viewer of a draft, and a removed member get the same 404 as for viewing.
- In a browser at 360 px wide: a viewer taps Save and gets `photo-<day>.jpg` without a location.
- On a real iPhone: "Save Image" appears in the share sheet and puts the picture in Photos. **No test here can show that.**

# Photo manager: the Photos page, step 1 (row 156)

Status: **approved by Andrew on 2026-12-29**, with way A (two steps) and the four calls at the end. Step 1 is live since 2026-12-30 (#358).

## Why
- "Make /photos looks and feel more like the interface for adding photos to an entry." "Make it a more fully featured photo management tool. Since that is the one place a user can manage photos for their entire account." (Andrew, 2026-12-29)
- Today it is one long grid without dates. A tap opens a photo, and a small × deletes that one.
- Live, 2026-12-29: 200 photos, 194 of them one person's; 23 on no entry; 11 without a date; 41 with a place.

## Goals
1. Find a photo by its day.
2. Do one thing to several photos at once: delete, add to an entry, send to a friend.
3. Undo a deletion for 30 days.

**Not goals:** albums, editing pictures, sharing the library itself. **It must never** ask anybody to tidy up: a parent who never opens the page misses nothing (`design/00-vision.md`, "barely touched").

## Approaches
- **A. Two steps. Picked by Andrew.** The everyday part first.
- **B. All at once.** One release, a longer wait, more to check in one go.

Step 2, its own design: filters "Not on an entry" and "No date", the entries a photo is on, largest first, fixing a wrong date, downloading several. Searching by place waits: few photos have one.

## The page
```
Photo library                    [Select]
[Upload photos] [Google Photos]
385 MB of 100 GB               Recently deleted

Saturday, December 14           Select all
[pic✓] [pic✓] [pic ]
              Show more
-----------------------------------------
2 selected  [Add to entry] [Send] [Delete]  [Cancel]
```
- Photos by day, the newest day first, "No date" last; the day is the one it was here, not in UTC. "Show more" adds days, as on an entry. The day group is one shared part, used here and in `LibraryPicker`, so the two stay alike.
- **A tap opens the photo full screen** (Andrew). Next and previous follow the page's order.
- **A long press or a right click selects** (Andrew). So does "Select", for people who can't guess that, and for a keyboard or screen reader. While selecting, a tap ticks. "Cancel" or Esc ends it.
- A long press is half a second without moving; a scroll never selects. The browser's own picture menu stays away on the grid only: full screen has "Save photo".
- The × on each photo goes. It is easy to hit by mistake on a phone, and deleting one photo is: long press, Delete.
- Upload, Google Photos, the storage line and the import notice stay.

## Delete, and Recently deleted
- The question says what will happen: "Delete 5 photos? 3 of them are on entries, and come off those too. You can restore them for 30 days."
- All of them or none, in one request, up to 200 at a time.
- **Recently deleted** (`/photos/deleted`): by day of deletion, each with the days it has left, and "Restore" for the ticked ones. Only the person who owns them sees them.
- Restoring puts a photo back in the library, and back on each entry it was on if the person can still edit that diary and the entry has room. Then it says what happened: "Restored 5 photos. 1 is not back on its entry, which is full."
- No room in the plan's storage: nothing is restored, and it says why. Uploaded again since: the copy in the library stays, and it says "Already in your library".
- What is kept, and for how long, doesn't change: erased after 30 days, by the same nightly job. A restored photo stays restored after a backup is put back (the deletion list records both, migration 0069). Tested, not assumed.
- Photos somebody sent them (the box) aren't in the library and behave as today.

## Add to an entry
- "Add to entry" opens a list: the entries of diaries they can edit, those nearest the photos' days first, with a search. First in the list: "New entry on December 14", a draft with these photos.
- The plan's limits hold. If only some fit, it says how many went in, and the others stay ticked, as in the picker.

## Send to a friend
- Friends by name only. A link for somebody without an account stays on an entry's "Send photos".
- Up to 20 at a time, as today. The friend gets their own copy, without place or camera data. **It can't be taken back**, and the page says so before sending.
- **Their own photos only**, which is all the library holds. If some are on an entry that is "Just for us", it says so first: "1 of these is on an entry that is just for the two of you." It warns and doesn't stop them.
- The owner of a diary isn't told when an editor sends a photo from the editor's own library, also if it is on one of the owner's entries: it is the editor's own upload. Sending from an entry still tells the owner.
- A photo already in the friend's box isn't sent twice.

## On the server
- `GET /v1/photos` says for each photo on how many entries it is.
- New: delete several, list deleted, a small picture of a deleted photo (its owner only), restore several, send from the library.
- `photo_shares.diary_id` may be empty: a share from the library belongs to no diary. One migration. The release before this doesn't expect that, so the way back is checked before release.

## Our promise to families
No AI, no new company, no new kind of data. `/privacy` changes in the same release: a deleted photo can be restored until it is erased.

## Verification
- Tests first, for every rule above, also: another person's photo can't be deleted, restored, seen or sent; an entry they can no longer edit gets nothing back.
- Browser tests on a phone-sized screen: 40 photos over 6 days, 5 ticked across two days, each action once; scrolling selects nothing; no sideways scroll; everything also by keyboard.
- **On a real iPhone and Android phone (Andrew):** a long press selects, and the browser's own menu stays away. I can't check that here.
- Live, with test accounts: delete 3, restore 2, add 2 to an entry, send 1 to a friend; then the accounts are deleted.
- The next restore drill has a photo that was deleted and restored.

## My calls, to correct
The × goes. "Recently deleted" has no "erase now". Warn, don't stop, for "Just for us". The owner isn't told about an editor's own library.

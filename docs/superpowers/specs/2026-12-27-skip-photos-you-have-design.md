# Skip a photo you already have

"Andrew" marks what he decided. "Call" marks what Claude filled in and Andrew can change.

## Why

A parent picks forty photos and closes the tab halfway. They pick the same forty again, and the ones that had already arrived are in the library twice. `2026-12-22-uploads-that-finish-design.md` made one pick arrive once; it left the second pick open (its Deferred).

Andrew, asked 2026-12-24 whether Perfect Day should skip a photo you already have, with a note like "Already in your library", and told that it means keeping a fingerprint of each photo on our server: **yes**.

**The vision's four tests** (`design/00-vision.md`): serves *effort* (pick everything again, nothing to tidy up after). *Private* pays a little: a new thing is kept about each photo, so it is made useless to anyone but the server. No effect on what the family sees, or on *true*.

**Promise to families** (`design/08-security-privacy.md`): touched. Something new is kept, so `/privacy` says so in the same release. Nothing goes to anyone new and nothing new goes to the AI, so there is no off switch and `/ai` stays as it is.

## Goals

1. The same photo picked again is stored once, and its row says "Already in your library" (Andrew).
2. On an entry, the photo you have is put on the entry. If it is there already, the row says so.
3. The fingerprint is no use to someone with a copy of the database, and tells nobody anything about anyone else.

## Non-goals

- **Pictures that look alike.** Only the same picture, to the last pixel, taken at the same time and place. A cropped, edited or re-sent copy is another photo.
- **Tidying up.** Photos that are in a library twice today stay as they are. Nothing is merged or deleted.
- **Skipping the sending.** The photo is still sent; the server recognises it when it has arrived. To skip sending, the phone would have to work out a fingerprint itself, and the server's key must never leave the server.

## Anti-goals

- Telling anyone that somebody else has a photo.
- A family's photo lost because a check was wrong. When in doubt, it is stored.

## The fingerprint (call)

`HMAC-SHA256(key, what makes the photo)`, 32 bytes, with

`key = HKDF-SHA256(MASTER_SECRET, salt = account id, info = "photo-fingerprint/v1")`

This is how the key that wraps each account's photo keys is made (`photo_crypto.py`), with a purpose of its own.

- **Not a plain SHA-256:** anyone with a copy of a picture and of our database could look up which family has it. Without `MASTER_SECRET` this can't be tested. (Someone who has that too can decrypt the photos themselves.)
- **Different per account:** the same picture in two accounts has two unrelated fingerprints, so the table can't show who has the same photo.
- **It stays inside.** It is in no API answer, log line, telemetry or admin page. PostgreSQL writes the values of a refused duplicate into its own log (`DETAIL: Key (…)=(…) already exists`), and those lines are collected, so a photo is inserted with `ON CONFLICT DO NOTHING`, which is not an error and logs nothing.
- **It goes with the photo:** it is a column of the photo's row, so erasing the photo or the account erases it.

Migration 0072: `photos.fingerprint` (bytea, empty for older photos), and the unique index `ux_photos_user_fingerprint` on account and fingerprint, over photos that are not deleted. Rolling the app back needs no downgrade: the previous release ignores the column.

## Whose photos, and which

Only the library of the person who is uploading, and only photos **they uploaded themselves**. Each way in (call):

| Way in | Checked? | Why |
|---|---|---|
| Upload on the Photos page or an entry | yes | this is what Andrew decided |
| Google Photos | no | Google's own id already stops the same pick twice. Google hands the file out [without its location](https://developers.google.com/photos/picker/guides/media-items), so it would rarely equal the one on the phone |
| Guests' photos | no | re-made on arrival, so never equal to anyone's file. A guest's answer is the same whatever is in the family's library |
| Photos another parent sends | no | re-made too. And the person should get what was sent to them, in the box where they look for it |

Those rows keep no fingerprint at all: what isn't used isn't kept.

## What happens on an upload (call)

1. The body is read, as now.
2. The same `X-Upload-Id` as before: the first photo, as now. This is one upload arriving twice, so it is **not** called "already in your library".
3. The same fingerprint in this person's library: that photo is the answer. Nothing is stored.
4. Otherwise the photo is stored, with its fingerprint.
5. **Two at the same moment** both pass step 3. The unique index lets one in; the other waits for it, removes its own files, and answers with the first.

**What the API says.** `POST /v1/photos` answers as before (201 and the photo) with one more field, `already_in_library`. `POST /v1/entries/{id}/photos` gets `already_on_entry`. A web tab from before the release ignores both and says "Added", which is still true: the photo is in the library, or on the entry. A new tab against the previous release finds no field and says "Added" too.

**Storage limits.** A photo you have needs no room, so step 3 comes before the check for room. An upload that is refused for room looks once more, in case its twin was stored in between and took the last of it. Putting the photo on an entry goes through the same check as any library photo: if it doesn't count toward the diary's owner yet, they need room for it.

## A deleted photo, picked again: stored anew (call)

A deleted photo is kept 30 days and then erased. Picking the file again in that time gives a new photo; the deleted one is not brought back.

- **Entries.** A deleted photo keeps its links to the entries it was on. Bringing it back would put it back on all of them, without a word, in front of everyone who reads them. Perhaps that is why it was deleted.
- **What we promise.** The app says a deleted photo is gone, and `/privacy` that it is erased after 30 days. Both stay true.
- **The list of deletions** (migration 0069) keeps its one record: that photo, deleted. After a restored backup it is deleted again, and the new photo is another photo.
- **The cost:** the file is stored a second time for at most 30 days. It counts toward nobody's storage.

So the unique index and the check leave deleted photos out.

## Photos from before this change: left as they are (call)

They have no fingerprint, so picking one of them again stores it again, as today.

- A background job would have to fetch and decrypt every photo on the small server that also runs the app, fill each one in, and step around the duplicates that exist. There were 172 photos on 2026-12-27, so it would take minutes, not days. But it is a job to write, watch and remove, for photos that are seldom picked again: the case Andrew described happens within minutes, and is covered from the release on.
- If it turns out to matter: when an upload has no match, compare it with older photos of the same person and exactly the same size, and fill in the fingerprint of the one that matches. That needs no job.

## A photo that changes owner

When an account is erased, its photos in other people's diaries move to the diary's owner (`workers/handover.py`). The fingerprint was made for the old account, so it is **dropped** in the same update that changes the owner. Making a new one would mean fetching and decrypting each photo in the middle of an account deletion. The new owner didn't upload that photo either, so nothing is said about it.

## Approaches weighed

- **A keyed fingerprint per account: chosen.** One indexed look per upload, and the database itself can refuse the second of two.
- **A plain hash.** Simpler, and the same everywhere, which is what is wrong with it.
- **No fingerprint: compare the size, then fetch, decrypt and compare the photos that have it.** Keeps nothing new. But each photo picked again costs a fetch and a decryption, forty in a row in the case above, and nothing in the database can stop two at the same moment.
- **Remember in the browser what was sent.** Gone in another browser or on another phone, and a list of a child's photos would stay on a device that may be shared.

## What people see

| Where | The row says |
|---|---|
| Photos page | Already in your library |
| On an entry, the photo is now added to it | Already in your library. Added to this entry. |
| On an entry that has it | Already on this entry |

If the answer to adding it was lost and it had to be asked again, the row says the second line: the app can't tell then who put it there.

`/privacy`, "What we collect" (**wording for Andrew to approve**): "A fingerprint of each photo you upload: a code made from the file, so that we can skip a photo you already have. It is made with a secret key and is different for every account, so it can’t show who else has the same photo. It is erased with the photo."

## Limits to know

- The same picture as a file and from Google Photos can still be there twice.
- An iPhone converts a HEIC photo each time it is picked in a browser. The same phone gave the same picture four days apart (below). Another phone, or a later version of iOS, may convert it differently; then it is another photo to us.
- If a photo's stored file were ever lost while its row stayed, picking it again would still say you have it. Deleting the broken photo first makes the next pick a new one.
- On a Free entry (one photo) the panel closes once the photo is on it, as it does today, so the note is hardly seen there.
- If `MASTER_SECRET` were ever changed, fingerprints from before would match nothing, and those photos would be like the ones from before this change.

## Verify

- `tests/unit/test_photo_fingerprint.py`: keyed, per account, not the plain hash, in no answer.
- `tests/integration/test_skip_photos_you_have.py`: each rule above, among them two at once, full storage, other accounts, deleted photos, and PostgreSQL's log.
- `tests/integration/test_migration_0072.py`, `test_handover.py`.
- Web: `photoUploadQueue.test.ts`, `AddPhotos.test.tsx`. Browser: `e2e/skip-photos.spec.ts`, `storage.spec.ts`.
- After deploy, with a throwaway account: send one photo twice with two `X-Upload-Id`s; expect one id, and `already_in_library` true the second time.

## Changed after the build (2026-12-27): not the whole file

The first build compared whole files. One iPhone photo that had been uploaded twice, four days apart, showed that this would never work: both files had 2,866,437 bytes and every pixel was the same, but 27 bytes differed, all in the EXIF field MakerNote, where the phone writes a new code at each pick. The 12 newest uploads were all from iPhones.

So `services/photos.what_makes_a_photo` decides: for a JPEG, everything except the segments that describe the picture (EXIF and XMP, IPTC, comments), plus what we use of those: which way up, when and where. A photo whose date or place was changed on the phone therefore counts as another one, and nothing a person added is lost. Every other kind of file counts whole.

This rests on one pair from one iPhone. If photos are still added twice, compare two such files the same way.

# Photo uploads that finish

Status: **built 2026-12-22 and 23, not deployed.** "Call" marks what Claude decided and Andrew can change. Nothing here was decided by Andrew in a repo document.

## Why

Interrupted uploads are the most repeated complaint about apps like this one. A parent picks twenty photos, the phone locks or the train enters a tunnel, and the photos are not there later. The core goal (`design/00-vision.md`) is a diary that takes almost no effort: picking the photos should be the whole job.

**What happened before (read from the code; phones not tested):**

- **The network drops, the phone locks, or the person switches apps.** The browser cuts the upload; the row turned red, "The upload didn't finish", with Try again. Nothing went again by itself. The rest of the pick then failed one after another, each needing its own tap. An upload that hung was given up after 60 seconds.
- **Nothing kept the screen on**, so a long batch met the phone's own lock.
- **An answer lost on the way back** left the photo stored on the server and red on the phone. Try again stored it a second time. Attaching twice was safe one after the other, but the same attach sent twice at once could be refused ("1 photo per entry", because of itself) or fail.
- **The sign-in token (15 minutes) running out** was refreshed and tried once more. But if the refresh could not reach the server, the person was told they were signed out.
- **Closing the tab** lost the rest without a word. Moving to another screen in the app did not: the uploads carried on.

## Goals

1. An interrupted photo goes again by itself.
2. No photo is stored or attached twice, whatever got lost on the way.
3. The screen stays on while photos upload.
4. The browser asks before the tab is closed with photos unfinished.
5. A real refusal is said once, in plain words, and not repeated.

## Non-goals

- **Uploading in the background.** A web page can't promise it, and the app never says it does.
- **Keeping photos in the browser** to survive a closed tab: a child's photos would stay on a device that may be shared.
- Photos from guests (`GuestPhotoUpload`), which has its own queue and rules.
- Recognising the same picture picked twice (see Deferred).

## Anti-goals

- Using up someone's mobile data by sending the same photo again and again.
- A screen held on for hours, or a prompt that nags when nothing would be lost.
- Photos picked by one person landing in another account on a shared computer.

## How it works (all call)

**Interrupted** means the connection failed, or the server could not be reached (408, 502-504, 520-524: a deploy looks like this). Everything else is a refusal: too large, not a photo, the plan, signed out, a server error. Refusals keep their words and Try again, and never go again by themselves.

| Situation | What happens | What the row says |
|---|---|---|
| Interrupted | Goes again after 2, 5, 15, 30, then 60 seconds: five tries, then it stops. | "Interrupted. Trying again soon." + Try now |
| Offline, or the page is not on screen | Waits, without using up tries. A second after the network or the person is back, it goes again. | "No connection. This photo goes on when you're back online. Keep this page open." + Try now |
| Five tries used up | Stops. Try again gives it five more. | "The upload didn't finish. Check your connection and try again." + Try again |
| Too many photos (429) | The whole queue waits for as long as the server asks (`Retry-After`, else 30 seconds), then carries on. | "Lots of photos at once, so this one waits its turn. Keep this page open." |

**Once only.** Every picked photo gets a random id, sent as `X-Upload-Id` with each try and kept in the photo's existing `external_id` column. That column's unique index (per account and source, deleted photos left out) makes the server answer a repeat with the first photo, even when both copies arrive together. No migration.

**A small question first.** Before sending an interrupted photo again, the app sends its id with an empty body. If the photo did arrive, that is the end of it. If the connection is still bad, a tiny request fails instead of a large one. And a refusal can always be read: the server refuses a 429 before reading the photo, which a browser still sending can report as a dropped connection.

**Attaching** looks again once it holds the entry, so a repeat finds its own photo there instead of being refused for the place it took.

**Signed in.** A token with under a minute left is refreshed before the photo is sent. "Couldn't reach the server to refresh" is an interruption; only a refused refresh says "You've been signed out". A photo is sent only under the account that picked it, and goes to the entry it was picked for.

**Screen.** Held with the Screen Wake Lock while photos move; let go when they are done, while waiting for a network or a busy server, or when nothing has moved for 5 minutes. Taken again when the person returns, because browsers drop it when a page is hidden. Silent where unsupported.

**Leaving.** The browser's own prompt, while a photo is unfinished or gave up after interruptions on the screen in front of the person. Not for refused photos. Moving to another screen in the app never asks, because the photos carry on.

**A cancelled upload in the logs.** A browser that goes away mid-upload was logged as `unhandled_exception` (seen in production on 2026-12-21). It is now `upload_cancelled` at info, with the bytes received and nothing else, for photos, guest photos and profile pictures. Nothing is stored before the whole body has arrived.

## Approaches

**Not storing a photo twice.**
- **A random id per pick, in `external_id`: chosen.** Exact, no migration, says nothing about the picture.
- A fingerprint of the picture. Also catches the same picture picked twice, but changes what a deliberate second copy does, and stores something that identifies a child's photo.
- Asking the server for its list and comparing. Guesswork, and slow with a large library.

**Where the queue lives.**
- **Plain code outside the component: chosen.** Moving around the app stops neither the photos nor the retries, the screen lock and the leave prompt around them.
- Inside the React hook, as before. The uploads carried on after leaving the screen, but anything built as an effect would have stopped.
- A service worker with background sync. Not in Safari, needs the photos stored in the browser, and promises what it can't keep.

## Weighed against the core goal

- **Less effort:** the gain. Pick once, and they arrive.
- **The family sees it:** photos that used to be missing are there.
- **Private:** nothing new leaves the browser or stays in it. The id is random and means nothing outside the photo's row.
- **True:** no change.

**Promise to families:** not touched. No new kind of data, nobody new receives anything, and the AI gets nothing. `/ai` and `/privacy` stay as they are.

## Limits to know

- iPhones and iPads don't show a leave prompt when a tab is closed.
- A phone may cut the connection without telling the page; the 60-second limit on a silent upload then starts the retry.

## Deferred

- The same picture picked again after closing the tab is stored again. (Done: `2026-12-27-skip-photos-you-have-design.md`.)
- After moving to another screen in the app, a photo that is refused or runs out of tries is not reported anywhere.
- A refresh whose answer is lost can sign a person out: the server has retired the old cookie, and beyond 30 seconds it treats its return as theft (`auth.py`, `GRACE_SECONDS`); within them it answers without a new cookie, so the next refresh fails the same way. This was there before and is about sign-in as a whole.

## Verify

- Server: `test_photo_upload_once.py` (repeat, two at once, other accounts, deleted, empty body, attach races), `test_upload_cancelled.py` (unit and integration).
- Web: `photoUploadQueue.test.ts`, `screenLock.test.ts`, `api.test.ts`, `AddPhotos.test.tsx`, the Photos page's test.
- Browser: `photo-upload.spec.ts`, "the network drops mid-upload": the first photo is stored but its answer lost, three never leave; all four finish untouched and exactly four are stored.
- After deploy: send one photo twice with the same `X-Upload-Id` from a throwaway account and expect one id; send half a body and expect one `upload_cancelled` info line and no `unhandled_exception`.

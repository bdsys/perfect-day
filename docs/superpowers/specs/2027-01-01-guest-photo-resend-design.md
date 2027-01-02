# The guest photo page sends a cut-off photo again (row 163)

Status: approved for building by Andrew on 2027-01-01 ("run them through plan, build, merge and deploy"); the choices below are Claude's, listed so he can change them.

## Why

Somebody at a party sends photos from a phone on shared Wi-Fi. A photo that is cut off is lost unless they notice and pick it again. People who are signed in don't have that problem since row 104. Core goal: the family gets the photos without anybody having to watch the page.

## Today

`GuestPhotoUpload.tsx` sends one photo after another and tries again only on 503 `busy`. `POST /v1/public/{token}/photos` can't tell a repeat from a new photo, so sending again after a lost answer could store it twice.

## What changes

**The server recognises a repeat.** The page makes a random id for each picked photo and sends it as `X-Upload-Id`, as the signed-in app does. `guest_photos` keeps it in a new nullable column `upload_id`, unique together with `sender_id`.

- A request with an id this sender has used is answered with the first photo, 201, and nothing is stored or queued again. This holds when the sender, the link or the diary is full: the photo already has its place.
- Two copies at the same moment store one photo. The caps are checked under the diary's lock, and so is the id.
- An empty body with an id asks "did it arrive?": the photo if it is stored, else the 415 that any empty body gets. The upload metric already leaves out requests without a body.
- The id is looked up for that sender only. Another sender's id, or another link's, finds nothing.
- No id: as today.

**The page sends again by itself.** What counts as cut off is what the signed-in queue counts (`isInterrupted` in `photoUploadQueue.ts`), plus our own time limit on a request.

- After a cut-off it waits 2, 5, 15, 30 and then 60 seconds (`RETRY_PAUSES_MS`), asks whether the photo arrived, and sends it if it didn't.
- While the phone is offline or the page is not on screen it waits without using up a try, and goes on a second after both are back.
- The five tries are for cut-offs in a row: a photo that gets through gives them back. Once they are used up, each photo left in the pick gets one try, so that 20 photos don't take 20 times two minutes to fail.
- 503 `busy` and the codes that stop a pick (`STOP_CODES`, 429) work as today.
- While it waits the status line says "Connection lost. Sending photo 2 of 3 again…". A photo that never gets through says what the signed-in app says: "The upload didn't finish. Check your connection and try again."
- While photos are being sent, leaving the page asks first, as in the signed-in app.
- A request that hangs is given up after 310 seconds, just over the server's own limit of 300 for reading a photo.

## Approaches

1. **An id per pick, as signed-in uploads have (chosen).** Known to work here, and the server already has the lock it needs.
2. **Recognise the photo by its content.** It would also catch the same photo picked twice, but that changes what guests see, and it needs a fingerprint of guests' photos that we don't keep today.
3. **Share the signed-in queue.** One set of code, but that queue is built around an account, a plan and an entry, and sends three at a time; the server takes three guests' photos at once in all.

## Left out

Keeping the screen on, a progress bar, and a "Try again" button for photos that failed: picking them again works.

## Families' data

No change in what is collected or who gets it. The id is random and says nothing about a person. `/ai` and `/privacy` stay true as they are.

## How to check

Cut a guest upload off part way: it arrives by itself, once. Cut off only the answer: there is still one photo.

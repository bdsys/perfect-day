# Friends, release 2: implementation plan (row 147)

**Goal:** Send an entry's photos, a wish list or an invitation to a friend by name.

**Spec:** `docs/superpowers/specs/2026-12-28-friends-design.md` (approved 2026-12-28), "Sharing by name" and "For the builder".

## Constraints

- Every send checks on the server that they are friends now, holding the friendship row: 404 `not_a_friend`.
- Never an email address; never a name, id or token in a log line, telemetry, an AI prompt or an email.
- Migration 0079, additive only.

**Changed from the spec:** `friend_sends` has `wish_list_id` and `party_id` with foreign keys instead of `kind` and `target_id`, so a deleted page takes its rows with it.

**Added to the spec:** the diary's owner hears when an editor sends its photos to somebody outside the diary, as with tags (row 148). `/privacy` carries the release day as its date: move `PRIVACY_VERSION` if this ships after 2026-12-28.

## Review focus

1. The friend is removed at the same moment as something is sent.
2. The friend's photo inbox or storage is full: the sender reads why, nothing is half sent.
3. The page was unpublished, its link turned off, or its date passed: no line in the bell, and the number on the bell agrees.
4. Sent twice, or by both parents: one line, and no second copy of a photo that is still in their inbox.
5. "Just for us": its photos can't be sent.

## Tasks

- [x] **Photos:** `POST /v1/entries/{id}/photo-shares` takes `friend_id`; the share is handed over at once, without a link, state `sent`. Bell line `photos`, leading to the photo inbox.
- [x] **Wish lists and invitations:** migration 0079; `services/friend_sends.py`; `POST /v1/wish-lists/{id}/send` and `/v1/parties/{id}/send` `{user_id}`, which return the page as its other routes do; `sent_to` for those who manage the page. Bell lines `wish_list` and `party` with the page's address, looked up when the bell is read.
- [x] **Web:** "Send to Kate" on Send photos and under a page's link; the bell's lines; the friends page's intro.
- [x] **Pages and docs:** `/privacy` § Friends, `design/02-data-model.md`, `07-notifications.md`, `08-security-privacy.md`.
- [ ] Browser test, review, `make test-all`, dev stack check, PR; ask Andrew before the merge and deploy.

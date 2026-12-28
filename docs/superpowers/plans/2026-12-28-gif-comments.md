# GIFs in comments: implementation plan (row 149)

**Goal:** a comment can carry a GIF from KLIPY, loaded only by who taps it.

**Spec:** `docs/superpowers/specs/2026-12-28-gif-comments-design.md` (approved 2026-12-28).

## Constraints

- The server never calls KLIPY. The browser calls it only after a search or a tap: no referrer, no cookies, no `customer_id`.
- A comment keeps the plain slug, never search's `--k…` ending, an address or a file.
- The key is never in a log line, telemetry or an error text.

**Changed from the spec:** what KLIPY sees is always said, in the search and under comments with a GIF, instead of once per browser. The key travels with the comments (`TalkOut.gif_key`), so there is no route for it.

## Review focus

1. An entry with GIFs is opened and nothing tapped: no request to KLIPY.
2. No key, KLIPY down, or a GIF that is gone: the words and the page still work.
3. A slow search answers after a newer one.
4. A comment with only a GIF, on the release before this one.
5. A name is asked for first: the picked GIF is still sent after it.

## Tasks

- [x] **Server:** migration 0080 `entry_comments.gif_slug`; `CommentIn`, `CommentOut`, `TalkOut.gif_key`; `KLIPY_APP_KEY`.
- [x] **Web:** `lib/klipy.ts`; `GifPicker`, `GifComment`; `EntryTalk`.
- [x] **Pages and docs:** `/ai`, `/privacy`, `design/02`, `08`, the runbook for the key.
- [x] Browser test with a stand-in for KLIPY; a video with the real KLIPY for its production form (2026-12-28).
- [x] On a small screen the results open below the edge: scroll them into view.
- [x] Review: 2 findings, both fixed (Send left a tapped GIF behind; a taken-back GIF was still sent after the name).
- [ ] `make test-all`; dev stack check; PR; production key; ask Andrew before the merge and deploy.

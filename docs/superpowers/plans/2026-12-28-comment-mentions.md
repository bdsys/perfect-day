# @ in comments: implementation plan (row 151, part 2)

**Goal:** pick somebody with @ in a comment: their name is highlighted, their bell tells them, and an editor's pick from outside is tagged in the entry.

**Spec:** `docs/superpowers/specs/2026-12-28-tag-names-design.md` § 2, option A (Andrew, 2026-12-28).

## Decisions while planning

- `comment_mentions` (migration 0080): comment, person, and the name as written. GIFs' migration becomes 0081.
- `GET /entries/{id}/mentionable` says for each person whether picking them **opens** the entry. The comment sends that back; if it isn't so any more, nothing is saved (409 `mentions_changed`). Nobody opens an entry to somebody without having been told.
- An editor is offered all their friends, as the "With" line offers; who only reads is offered names they can already see there.
- One bell line for one act: a comment that tags somebody new in the entry says "tagged you", not also "mentioned you". A mention replaces the "commented" line of the same comment, and follows the same switch.
- The name must still be in the text when it is sent: deleting it takes the pick back.

## Review focus

1. A viewer, or a tagged friend, sends the id of somebody outside: refused, nothing opens.
2. The entry becomes "Just for us", or the person leaves, between the pick and Send.
3. The bell's count and its list agree.
4. A tagged friend learns nothing new of who is in the diary.
5. Somebody mentioned loses access: the line goes.

## Tasks

- [x] **Server:** table, `services/mentions.py`, the route, comments, the bell.
- [x] **Web:** `MentionBox` for both places, the comment box, highlighted names, the bell's line.
- [x] **Pages and docs:** `/privacy` § Friends, `design/02`, `07`.
- [x] Review: six findings, all in the comment box, all fixed with tests that failed first. The worst: a friend who was picked and taken back could still be tagged, by another person's name or one typed later. A pick now lives only as long as its name is in the text.
- [ ] Browser test; `make test-all`; dev stack check; PR; ask Andrew.

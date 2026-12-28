# Friends, release 1: implementation plan (row 147)

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Two people can become friends, and a diary can be shared with a friend by name.

**Architecture:** One row per pair in `friendships`, one row per link in `friend_links`; `services/friends.py` is the only reader and writer. The bell works its two new lines out from existing rows, as it does for everything else.

**Spec:** `docs/superpowers/specs/2026-12-28-friends-design.md` (approved 2026-12-28)

## Global constraints

- Being friends opens nothing but a name and a profile picture. Never an email address.
- One answer, 404 `link_inactive`, for a link that is unknown, used, expired or turned off.
- Limits: 200 friends, 20 open links, 7 days. Automatic friends are never refused by the 200.
- A friend's id, a token or a name never goes in a log line, telemetry, an AI prompt or an email.
- Migration 0077, additive only: the release before it keeps working on this schema.

**Changed from the spec:** the link is `/s/friend-{token}`, not `/f/{token}`. `/s/` is already redacted in Caddy's logs, sent with no-store, noindex and no-referrer, kept out of browser telemetry, and on Cloudflare's no-beacon rule. The API takes the token in the request body, never in the path. Cost if wrong: a new address later.

## Review focus

1. Two people open the same link at once: one becomes a friend, the other gets `link_inactive`.
2. They are already friends, or both made a link for the other: no error, still one row.
3. The friend already has a pending email invite to the diary: it goes, and doesn't take a place in the people limit.
4. A friend whose account is waiting to be deleted: not in the list, can't be picked, back after a restore.
5. The person who opened the link has no display name: asked for one, then goes on.

## Task 1: Friendships and links in the API

**Files:** migration `0077_friends.py`; `models/__init__.py`; create `services/friends.py`, `routers/v1/friends.py`; modify `main.py`, `routers/v1/people.py`, `routers/v1/sharing.py`, `workers/handover.py`, `services/taken_back.py`, `design/02-data-model.md`; tests `test_friends.py`, `test_migration_0077.py`, and in `test_people_avatar.py`, `test_handover.py`, `test_taken_back_*.py`.

**Interfaces:**
- `friends_of(db, user_id) -> list[User]`; `are_friends(db, one, other) -> bool`; `make_friends(db, one, other) -> None` (repeatable); `unfriend(db, one, other) -> bool`; `friends_with(user_id) -> ColumnElement[bool]` for a query on `User`.
- `GET /v1/friends` -> `{friends: [{id, name, avatar, diaries: [{id, name, yours}]}], links: [{id, token, expires_at}]}`
- `DELETE /v1/friends/{user_id}` 204 or 404. `POST /v1/friend-links` 201. `DELETE /v1/friend-links/{id}` 204.
- `POST /v1/friend-links/look` `{token}` -> `{person, state: "open" | "own" | "friends"}`; `POST /v1/friend-links/accept` `{token}` -> `{person}`.

- [ ] Failing tests for each endpoint, each limit, the review focus, the automatic friends (invite accepted, diary handed over, migration), pictures, and restores.
- [ ] Implement, run, commit.

## Task 2: Share a diary with a friend

**Files:** `routers/v1/sharing.py`, `services/bell.py`, `diary_permissions.added_by_user_id` (in 0077); tests `test_sharing_friend.py`, `test_bell_friends.py`.

- `POST /v1/diaries/{id}/members` `{user_id, role}` -> 201 `MemberOut`. Owner only; 404 when not friends; the checks an invite makes (writable, name, already a member, editors, people limit).
- Bell kinds `friend` (somebody accepted your link) and `diary_shared` (somebody put you in their diary).

- [ ] Failing tests, implement, run, commit.

## Task 3: Web

**Files:** create `app/profile/friends/page.tsx`, `app/s/[token]/FriendLanding.tsx`; modify `app/s/[token]/page.tsx`, `app/profile/page.tsx`, the Sharing page, `lib/api.ts`, `lib/talk.ts`, `lib/privacyPage.ts`; unit tests beside each; `e2e/friends.spec.ts`.

- [ ] Failing tests, implement, run, commit. The words are the spec's.

## Verify

As the spec's Verify section. Also one test that a friend gets a 404 from the diary, its entries and its photos until it is shared.

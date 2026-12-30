# New comments on entries: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Test first, watch it fail.

**Goal:** the owner sees which entries have unseen comments or reactions.
**Spec:** `docs/superpowers/specs/2026-12-29-new-on-entries-design.md`
**Architecture:** `services/new_talk.py` answers "what is new, per entry"; the Diaries page sums it, the diary page lists it. Times are never moved back.

## Constraints
- Additive migration 0082: the release before works on the schema.
- Owner only; a member's call answers 204 and stores nothing.
- One small test job at a time on Andrew's computer; GitHub runs the whole suites.

## Review focus
- A comment that arrives between loading and marking stays new (`up_to` from the server's own `as_of`).
- An `up_to` in the future counts as now; an older one never moves the time back.
- After a hand-over, the new owner starts from `owned_since`, not from the old owner's looks.
- An entry far down the list, or without a title, still has its line in the box.
- An entry deleted, hidden or back to draft has no line.

## Task 1: server
Files: `alembic/versions/0082_entry_talk_views.py`, `models/__init__.py`, `services/new_talk.py`, `services/bell.py`, `routers/v1/{diaries,feed,talk}.py`; tests `test_new_talk.py`, `test_bell.py`, `test_agreement_routes.py`, `test_migration_0082.py`.
- `EntryTalkView(user_id, entry_id, seen_at)`, both FKs ON DELETE CASCADE, together the key.
- `new_on_own_entries(db, owner, diary_id=None) -> list[NewTalkOut]`; `NewTalkOut{entry_id, diary_id, title, entry_date, entry_end_date, comments, reactions}`, newest first.
- `mark_entry_talk_seen(db, user_id, entry_id, up_to)`, `mark_all_talk_seen(db, diary_id, up_to)`.
- `GET /v1/diaries/{id}/talk/new` -> `{as_of, entries}`; `POST /v1/diaries/{id}/talk/seen` and `POST /v1/entries/{id}/talk/seen`, body `{up_to}`, 204.
- `TalkOut.as_of`: only for the owner, and only without `before`.
- `POST /v1/diaries/{id}/entries/seen` does nothing for the owner.

## Task 2: web
Files: `lib/api.ts`, `lib/talk.ts` (`newTalkParts`), `lib/useNewTalk.ts`, `components/NewTalk.tsx`, the diary page, `diaries/page.tsx`, `EntryTalk.tsx`, `globals.css`, `lib/privacyPage.ts`; tests beside them; `e2e/new-on-entries.spec.ts` on a phone-sized screen.

## Task 3: documents and checks
`design/02`, `design/03`, `design/08`, tracker row 155. Code review. GitHub's checks. Then, with Andrew's yes, one full local run and the restart check, and his yes to release.

**Verify on the live site** with test accounts: two entries with news; opening one clears only that one; "Mark all as seen" clears the rest; the Diaries page agrees each time; then delete the accounts.

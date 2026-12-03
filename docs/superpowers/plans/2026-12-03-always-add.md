# "Always add events like this?" Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** After the owner picks a calendar event by hand, the entry page asks whether to always add events with that title, and one tap makes the rule.

**Architecture:** The server decides whether to ask and makes the rule (`app/services/always_rule.py`, two endpoints on the entry). It reuses `match_event`, so the page never repeats the matching. The page shows a card only when it was opened by a pick (`?fromPick=1`).

**Tech Stack:** FastAPI, SQLAlchemy async, PostgreSQL, Next.js, Jest, Playwright. No migration.

**Spec:** `docs/superpowers/specs/2026-12-02-automatic-entries-design.md`, "Piece 2"

## Global Constraints

- Copy, exactly: question `Always add "Soccer practice"?`; buttons `Yes, always` and `No`; after Yes, `Added. You can change it on the rules page`, where "rules page" links to `/diaries/{diaryId}/rules`.
- The rule: title `equals` the event's title; `source='auto_learned'`; enabled; options `{"recurring": "per_instance", "multi_day": "per_day"}`. It works from now on.
- Not asked when: the title is empty, any rule (on or off) already matches the event, or the diary is read-only.
- "No" and ignoring the card save nothing. Picking the same title later asks again.
- Owner only. No event title in any log.
- Andrew's rules: `make test-all`, then the dev-stack check, before a merge; the deploy needs its own OK.

## Decisions this plan makes (Andrew can change them)

1. **The server makes the rule at its own endpoint.** The spec had the page send `source` to the normal create call. Then any client could label any rule Auto-created. The spec's line is updated; piece 3 decides for itself.
2. **The rule is named** `Events called Soccer practice`, next to the name rule's `Events that mention Emma`.
3. **Yes sends back the title the card showed.** If the event was renamed meanwhile, no rule is made and the card asks about the new title.
4. **Reloading the page after "No" asks again.** Nothing is saved, as the spec says.
5. **Learned rules don't stop the name rule (Andrew: yes, 2026-12-03).** Today a diary that has any rule never gets the name rule. Then tapping "Yes, always" in a diary with no name would stop the name rule for good. Only rules the owner wrote (`source='user'`) and AI rules count; `auto_learned` ones don't.

## Review Focus

1. A very long title, or one with no spaces: the card wraps and nothing runs off a phone screen. (Task 3)
2. Two quick taps, or a tap sent twice by a bad connection: one rule, and the page says Added both times. (Task 2)
3. The event is renamed or removed in Google between the pick and the tap: no rule for a title the owner didn't see. (Task 2)
4. The question can't load, or Yes fails: the entry page still works, and a failed Yes can be tried again. (Task 3)
5. The entry is being written by AI, or the owner opens Edit, while the card is up: the draft still arrives, and edits aren't lost. (Task 3)

---

### Task 1: Decide whether to ask

**Files:**
- Create: `apps/api/app/services/always_rule.py`
- Modify: `apps/api/app/routers/v1/rules.py`
- Test: `apps/api/tests/integration/test_always_rule.py`

**Interfaces:**
- Produces: `async def always_title(db: AsyncSession, entry: Entry, diary: Diary) -> str | None` (the tidied title to ask about, or None); `def always_condition(title: str) -> dict` (`{"field": "title", "op": "equals", "value": title}`); `GET /v1/entries/{entry_id}/always-rule` → 200 `{"title": str | null}`.

- [ ] **Step 1: Write the failing tests.** A helper picks an event over the API (`POST .../entries/from-event`, with `enqueue_entry_draft` patched).
  - `test_asks_about_a_picked_event`: summary `"  Soccer   practice "` → `{"title": "Soccer practice"}`.
  - `test_does_not_ask`, parametrized: empty summary; summary of spaces; no summary; an enabled rule that matches; a disabled rule that matches; a rule that matches by description; an entry with `creation_source` `rule` and one with `manual`; an entry with no event; an entry with two events → `{"title": None}`.
  - `test_a_rule_for_another_title_still_asks`: rule equals `"Dentist"` → asks.
  - `test_a_rule_in_another_diary_still_asks`.
  - `test_a_read_only_diary_does_not_ask`: second diary on Free, made while on Plus → `None`.
  - `test_only_the_owner`: an editor gets 403; a stranger gets 404; no login gets 401; a deleted entry gets 404.
- [ ] **Step 2: Run them.** `cd apps/api && .venv/bin/pytest tests/integration/test_always_rule.py -q`. Expected: all FAIL (404, no such route).
- [ ] **Step 3: Implement.** `always_title` returns None unless `entry.creation_source == "calendar_pick"`, exactly one event is attached, the diary is writable (`is_diary_read_only`), and no rule of the diary matches (`match_event(rule.condition, payload)`, enabled or not). The endpoint loads the entry with `_get_entry_or_404`, then `_get_diary_or_404(..., require_owner=True)`.
- [ ] **Step 4: Run them.** Expected: all PASS.
- [ ] **Step 5: Commit.** `feat(api): say whether to ask about always adding a picked event`

### Task 2: Make the rule

**Files:**
- Modify: `apps/api/app/services/always_rule.py`, `apps/api/app/routers/v1/rules.py`, `apps/api/app/services/name_rule.py` (`_make`)
- Test: `apps/api/tests/integration/test_always_rule.py`, `apps/api/tests/integration/test_name_rule.py`

**Interfaces:**
- Consumes: `always_title`, `always_condition`.
- Produces: `async def make_always_rule(db: AsyncSession, entry: Entry, diary: Diary, title: str) -> AutoCreationRule | None`; `POST /v1/entries/{entry_id}/always-rule` with `{"title": str}` → 201 `RuleOut`; 409 `not_offered`; 403 `tier_limit` on a read-only diary.

- [ ] **Step 1: Write the failing tests.**
  - `test_yes_makes_the_rule`: 201; name `Events called Soccer practice`; condition, options, `enabled` and `source` as in Global Constraints; the list shows one rule.
  - `test_the_next_one_becomes_a_draft`: after Yes, a new ended event "soccer practice" gets an entry from `evaluate_due_events`; "Soccer practice (away)" gets none; an event already checked before Yes gets none.
  - `test_two_taps_make_one_rule`: two POSTs at once with `asyncio.gather` → both 201 with the same id, one rule.
  - `test_a_repeat_returns_the_same_rule`: POST twice in a row → same id.
  - `test_a_renamed_event_is_not_offered`: the event's summary changes after the GET → 409 `not_offered`, no rule.
  - `test_not_offered`: POST for each case in `test_does_not_ask` → 409, no rule.
  - `test_a_read_only_diary_is_refused` (403), and the owner checks of Task 1 for POST.
  - `test_no_title_in_logs`: `capture_logs()` around Yes; the title is in no log line.
  - In `test_name_rule.py`, `test_an_always_rule_does_not_stop_the_name_rule`: an unnamed diary with one `auto_learned` rule; adding a name makes the name rule. The existing test that a `user` rule stops it stays.
- [ ] **Step 2: Run them.** Expected: all the new ones FAIL.
- [ ] **Step 3: Implement.** Lock the diary row first (`with_for_update(key_share=True)`), then read the rules. If an `auto_learned` rule with exactly `always_condition(tidy(title))` exists, return it. Otherwise make one only if `always_title(...) == tidy(title)`. In `_make`, the `exists()` also needs `AutoCreationRule.source != "auto_learned"`.
- [ ] **Step 4: Run them,** with `test_name_rule.py`. Expected: all PASS. Remove the lock and check that `test_two_taps_make_one_rule` fails; put it back.
- [ ] **Step 5: Commit.** `feat(api): one tap makes a rule for a picked event's title`

### Task 3: The card

**Files:**
- Create: `apps/web/src/components/AlwaysAddCard.tsx`, `apps/web/src/components/__tests__/AlwaysAddCard.test.tsx`
- Modify: `apps/web/src/lib/api.ts`, `apps/web/src/app/entries/[entryId]/page.tsx`, its test, `apps/web/e2e/pick-waits-for-draft.spec.ts` (mock the new route)

**Interfaces:**
- Produces: `api.rules.getAlways(entryId: string): Promise<{ title: string | null }>`; `api.rules.makeAlways(entryId: string, title: string): Promise<Rule>`; `AlwaysAddCard({ entryId, diaryId }: { entryId: string; diaryId: string })`. The page renders it after the photo controls when `fromPick && entry.can_edit`, and hides it with `hidden` while editing, so its state is kept.

- [ ] **Step 1: Write the failing tests.**
  - Card: shows the exact copy; shows nothing for `title: null` and when the load fails; No hides it and sends nothing; Yes sends the shown title and shows the exact "Added" copy with the link; both buttons are disabled while Yes is being sent; a failed Yes shows `Couldn't add it. Try again.` and Yes works again; a 409 asks the server again and shows the new title, or hides when there is none; a 300-letter title has `overflowWrap: 'anywhere'`.
  - Page: the card shows with `?fromPick=1`; without it `getAlways` is not called; not for `can_edit: false`; opening and cancelling Edit keeps "Added".
- [ ] **Step 2: Run them.** `cd apps/web && npx jest AlwaysAddCard entryId`. Expected: FAIL.
- [ ] **Step 3: Implement** with the existing `card`, `btn btn-primary` and `btn btn-secondary` classes, and `role="status"` on the "Added" line.
- [ ] **Step 4: Run them,** then `npx tsc --noEmit` and `npm run lint`. Expected: all PASS, no errors.
- [ ] **Step 5: Commit.** `feat(web): ask "Always add ...?" after picking an event`

### Task 4: The whole path in a browser

**Files:**
- Create: `apps/web/e2e/always-add.spec.ts` (real API, events seeded with SQL as in `name-rule.spec.ts`)

- [ ] **Step 1: Write the tests.** Pick "Soccer practice" → Yes → the rules page shows `Events called Soccer practice` and `Auto-created`; pick a second "Soccer practice" → no card. Pick "Dentist" → No → no rule; pick another "Dentist" → asked again. At 390 px wide in both light and dark mode with a 300-letter title: no sideways scroll.
- [ ] **Step 2: Run them.** `make test-e2e`. Expected: all PASS.
- [ ] **Step 3: Commit.** `test(e2e): always add a picked event`

### Task 5: Docs and checks

**Files:**
- Modify: `design/03-api-surface.md`, `design/02-data-model.md`, the spec (piece 2 as built; piece 3's source line), `POC_PHASE2_TODO.md` (row 26; row 79 live, already edited)

- [ ] **Step 1: Update the docs** and commit: `docs: always-add question; row 79 live`
- [ ] **Step 2: Fresh review** of the whole branch, then one fix pass.
- [ ] **Step 3: `make test-all`** (`unset COMPOSE_PROJECT_NAME`). Expected: exit 0.
- [ ] **Step 4: Dev-stack check** with `COMPOSE_PROJECT_NAME=perfect-day`: `make up`, `make migrate`, `make down`, `make up`, `make test-smoke`, `make down`. Expected: each exits 0, smoke 17 of 17.
- [ ] **Step 5: By hand on dev:** pick "Soccer practice", tap Yes, and the next one becomes a draft after it ends.
- [ ] **Step 6: PR,** 12 checks green, merge. **Ask Andrew before deploying.** After the deploy: smoke 17 of 17, counts unchanged, no errors in the logs, Andrew picks an event on their phone.

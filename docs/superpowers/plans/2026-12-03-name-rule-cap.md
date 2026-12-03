# Name Rule 5-Draft Limit (row 79) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The name rule makes at most 5 drafts from past events: the newest 5 matches, chosen once per diary and name.

**Architecture:** The name rule stores where "past" ends (`past_until`) and which past events it may use (`past_picks`, at most 5 event ids). The rule engine skips a past event that is not a pick. The first scan stores its past events itself, runs the other rules, and only then chooses the newest 5, so the order of background jobs does not matter.

**Tech Stack:** FastAPI, SQLAlchemy async, Celery, PostgreSQL, Alembic; Next.js for one parameter.

**Spec:** `docs/superpowers/specs/2026-12-03-name-rule-cap-design.md`

## Global Constraints

- Limit: `PlanLimits.name_rule_past_drafts`: 3 on Free, 5 on Plus and Family (Andrew, 2026-12-03, after the build began; it replaced the constant `NAME_RULE_PAST_DRAFTS = 5` named below). Look-back: `NAME_RULE_DAYS = 30`, unchanged.
- Never limited: a backfill inside its dates, "Apply to past days" on the name rule, and rules the owner wrote.
- A match that is not chosen stays in the event picker. A later scan must not draft it.
- A retry or a second scan can't add another 5. A deleted draft doesn't free a spot.
- "Newest" is by start (`occurred_at` descending, nulls last, then `ends_at` descending, then `id`), in every diary, including oldest-first ones.
- Migration 0029 works with the release before it.
- Lock order, everywhere: the name rule's row first, then event rows.
- Logs hold ids and error types only, never event text.
- Never `ruff format` the whole tree. Stage explicit paths. Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Branch `feat/name-rule-cap`, worktree `.worktrees/docs-cap`. API tests run from `apps/api`. Save pytest output to a file and read its tail.

## Decisions this plan makes (the spec left them to the builder)

- **Past:** ended (no end: started) at or before `past_until`. `past_until` is the time of the first choice. While it is NULL, every ended event counts as past. An event with no time at all is never past, as today.
- **An event an owner's rule takes** uses no spot: choosing happens after all rules have run, from events with no entry.
- **A failed event** keeps its spot and is tried again at each scan, so a sixth never takes its place. If it can never be made, there are 4 drafts. This reads "must not use a spot" as "must not cost a draft when it can be retried".
- **Fewer than 5 found:** free spots stay open for past events stored after the choice (a second calendar, a short "Past days" first scan, an event typed in late). The end of each scan fills them, newest first, for 30 days.
- **A failed calendar read:** no choice unless matches are already stored.
- **A rule that is off at the first scan:** the choice is "none", so turning it on later drafts only new events, as today.
- **A handed-over diary:** the choice is cleared, because the new owner connects a new calendar.
- **Existing diaries:** one with a calendar cursor or any event gets `past_until` = 1970, so nothing is limited. Others get NULL. (Live on 2026-12-03: 1 name rule, not scanned, no events, so it gets the limit.)
- **Not covered:** a name rule the owner sets to "one entry per series" counts events, not entries, so 5 events of one series make 1 draft. A diary restored from the trash whose rule was never made gets up to 5 at its next scan.

## Review Focus

1. Two calendars where the second holds the newest events: the 5 are the newest across both. (Task 4)
2. The first calendar read fails, then works: nothing is chosen too early, then exactly 5. (Task 4)
3. A first scan with "Past days" 3, then a normal scan: never more than 5 in all. (Task 4)
4. The name is saved while a scan runs: the choice waits for the scan. (Task 5)
5. A past event typed into the calendar the next day: drafted only if a spot is free. (Task 3)

---

### Task 1: Columns and migration

**Files:**
- Create: `apps/api/alembic/versions/0029_name_rule_past_picks.py`, `apps/api/tests/integration/test_migration_0029.py`
- Modify: `apps/api/app/models/__init__.py` (`AutoCreationRule`)

**Interfaces:**
- Produces: `AutoCreationRule.past_until: datetime | None`, `AutoCreationRule.past_picks: list[str] | None` (JSONB, event ids as strings). CHECK `ck_auto_creation_rules_past_picks`: `(past_until IS NULL) = (past_picks IS NULL)`. Use `JSONB(none_as_null=True)`.

- [ ] **Step 1: Failing test** `test_up_and_down`, built on `test_migration_0028.py`'s scratch-database pattern. At 0028 insert four diaries with an `auto_name` rule: never scanned; scan cursor set; no cursor but one event; and an owner's rule on a fifth diary. After 0029:

```python
assert got["never"] == (None, None)
assert got["cursor"] == got["event"] == (datetime(1970, 1, 1, tzinfo=UTC), [])
assert got["user_rule"] == (None, None)
# the previous release inserts without naming the columns
# past_until without past_picks raises IntegrityError
# downgrade removes both columns; upgrade again works
```

- [ ] **Step 2:** `pytest tests/integration/test_migration_0029.py -q` → FAIL, no revision 0029.
- [ ] **Step 3: Implement** the migration (`down_revision = "0028"`) and the model columns. The update sets `past_until = to_timestamp(0), past_picks = '[]'` where `source = 'auto_name'` and the diary has `scan_jobs.last_calendar_cursor IS NOT NULL` or any `events` row.
- [ ] **Step 4:** Same command, plus `tests/integration/test_migration_0028.py` → PASS.
- [ ] **Step 5: Commit** `feat(api): columns for the name rule's past picks (migration 0029)`

### Task 2: The rule engine skips past events that aren't picks

**Files:**
- Modify: `apps/api/app/workers/rules.py`
- Test: create `apps/api/tests/integration/test_name_rule_cap.py`; modify the name rule fixtures in `test_name_rule_limit.py` and `test_backfill_worker.py`

**Interfaces:**
- Consumes: Task 1's columns.
- Produces: `name_rule_may_take(rule: AutoCreationRule, event: Event, now: datetime) -> bool` in `rules.py`; `SCANNED = {"past_until": datetime(1970, 1, 1, tzinfo=UTC), "past_picks": []}` in `test_name_rule_limit.py`.

- [ ] **Step 1: Failing tests** (reuse the helpers in `test_name_rule_limit.py`):

```python
# rule with past_until=None
test_before_the_choice_a_past_match_is_left_alone      # no entry, rules_evaluated_at set
# rule with past_until=_ago(1), past_picks=[picked.id]
test_a_pick_is_drafted                                 # ended 3 days ago, in past_picks
test_a_pick_is_drafted_after_the_30_days               # ended 31 days ago, in past_picks
test_another_past_match_is_not                         # ended 3 days ago, not in past_picks
test_an_event_after_the_choice_is_drafted              # ended 2 hours ago
test_an_owners_rule_still_takes_a_past_match           # entry made; matched rules == {owner rule}
test_applying_the_name_rule_takes_every_past_match     # 7 matches -> 7 entries
test_applying_an_owners_rule_does_not_lift_it
test_a_backfill_takes_every_match_in_its_dates         # sweep_due_events(name_dates=...): in -> entry, out -> none
test_the_rule_is_locked_before_the_event               # hold the rule FOR NO KEY UPDATE in a second session; start the evaluation; the event row can still be locked NOWAIT
```

- [ ] **Step 2:** Run the file → the held-back tests FAIL because entries are made.
- [ ] **Step 3: Implement.** In `evaluate_event_against_rules`, unless `lift_name_limit`, read the diary's `auto_name` rule `with_for_update(read=True)` **before** locking the event, and take `now` after both locks. Replace the `_past_name_limit` filter: exclude the name rule when `name_rule_may_take` is False. `name_rule_may_take` returns True when the event is a pick; else, with `over = ends_at or occurred_at`: True when `over` is None; False when `over < now - 30 days`; else `past_until is not None and over > past_until`.
- [ ] **Step 4:** Give the older fixtures `SCANNED` (they describe a diary already scanned). Run `pytest tests/integration/test_name_rule_cap.py tests/integration/test_name_rule_limit.py tests/integration/test_name_rule.py tests/integration/test_backfill_worker.py tests/integration/test_ended_events.py tests/integration/test_scan_counts.py -q` → PASS. No assertion in an older test may change; only fixtures.
- [ ] **Step 5: Commit** `feat(api): the name rule leaves past events alone unless they are picks`

### Task 3: Choose the newest 5

**Files:**
- Create: `apps/api/app/workers/name_picks.py`
- Test: `apps/api/tests/integration/test_name_rule_cap.py`

**Interfaces:**
- Produces:
  - `NAME_RULE_PAST_DRAFTS = 5`
  - `async def name_rule_waiting(diary_id: uuid.UUID) -> bool`: the diary has a name rule with `past_until` NULL
  - `async def pick_past_matches(diary_id: uuid.UUID, *, synced: bool) -> None`
  - `async def run_past_picks(diary_id: uuid.UUID) -> NameRuleRun`: evaluates picks with no entry and `rules_evaluated_at` NULL, through `tasks._evaluate_events` with `{}` options, in `_event_order`, `failure_log="name_rule_event_failed"`

- [ ] **Step 1: Failing tests**

```python
test_thirty_matches_give_the_newest_five               # days 1..30, all evaluated -> entries on exactly days 1-5
test_the_newest_five_in_an_oldest_first_diary          # an enabled per_series owner rule exists
test_choosing_again_adds_none                          # pick + run twice -> 5
test_two_choices_at_once_give_five                     # asyncio.gather of two pick+run
test_a_failed_pick_is_made_by_the_next_sweep           # _failing(newest) during run; then evaluate_due_events -> exactly newest 5
test_a_crash_after_choosing_is_finished_by_the_next_sweep  # pick only; then evaluate_due_events -> 5
test_a_deleted_draft_frees_no_spot                     # trash one; add a late past event; pick + run -> no new entry
test_an_event_an_owners_rule_took_uses_no_spot         # 7 matches, 2 already with an entry -> 5 more
test_a_late_past_event_takes_a_free_spot               # 2 matches chosen; a past event stored later -> drafted; with 5 chosen -> not
test_free_spots_go_to_the_newest                       # 3 chosen, 4 stored later -> the newest 2
test_free_spots_close_after_30_days                    # past_until=_ago(31)
test_no_choice_when_the_calendar_was_not_read          # synced=False, no matches -> past_until stays None
test_stored_matches_are_chosen_even_so                 # synced=False, 7 matches -> 5
test_a_read_calendar_with_no_matches_is_a_choice       # synced=True -> past_picks == [], past_until set
test_a_rule_turned_off_chooses_none                    # synced=True, enabled=False -> [] ; turned on later, past match not drafted
test_a_deleted_diary_chooses_nothing
test_skipped_matches_are_in_the_event_picker           # GET calendar-events lists the other 25; POST from-event on one -> 201
```

- [ ] **Step 2:** Run → FAIL, no module `name_picks`.
- [ ] **Step 3: Implement.** `pick_past_matches`, in one transaction:
  1. Lock the name rule of a live diary: `with_for_update(key_share=True, of=AutoCreationRule)`, `populate_existing`. None → return. Take `now`.
  2. First choice = `past_until` is None. If first and the rule is off: when `synced`, store `(now, [])`; return. If not first: return when off, when 5 are chosen, or when `past_until <= now - 30 days`.
  3. Candidates: the diary's events with no entry, not in `past_picks`, `now - 30 days <= coalesce(ends_at, occurred_at) <= (now if first else past_until)`; if not first, also `created_at > past_until`. Newest order (Global Constraints). Keep those `match_event(rule.condition, payload)` accepts until the free spots are full.
  4. If first, not `synced` and none found → return. Store `past_until` (first only) and the longer `past_picks` (assign a new list).
  5. Set `rules_evaluated_at = NULL` on the new picks, so any later sweep finishes them after a crash or failure.
- [ ] **Step 4:** Run the file → PASS.
- [ ] **Step 5: Commit** `feat(api): choose the newest 5 past matches for the name rule`

### Task 4: The scan

**Files:**
- Modify: `apps/api/app/workers/calendar_sync.py` (`sync_calendar`), `apps/api/app/workers/tasks.py` (`_scan_diary`)
- Test: `apps/api/tests/integration/test_name_rule_cap.py`

**Interfaces:**
- Consumes: Task 3.
- Produces: `sync_calendar(..., store_now: bool = False)`. With `store_now`, each event that has started is stored in process with `_ingest_calendar_event(..., queue_evaluation=False)`; one that raises is logged (`calendar_event_store_failed`, event id and error class) and handed to `ingest_calendar_event.delay`. Others are queued as today.

- [ ] **Step 1: Failing tests** through `_scan_diary`, with `_fetch_events` and the token mocked as in `test_calendar_connection.py`:

```python
test_a_first_scan_of_thirty_matches_drafts_the_newest_five  # run.entries_created == 5; 25 in the picker
test_a_second_scan_adds_none
test_a_match_the_next_day_is_drafted
test_the_newest_five_across_two_calendars              # calendar 2 holds the 3 newest
test_a_calendar_that_fails_first_then_works            # scan 1 raises -> 0 drafts, past_until None; scan 2 -> newest 5
test_past_days_3_then_a_normal_scan                    # 3 matches, then 30 -> 5 in all, the newest
test_one_event_that_cant_be_stored_is_queued           # ingest raises for one; delay called once with it
test_an_owners_rule_is_not_limited                     # 30 matches of an owner's rule -> 30
test_a_scanned_diary_still_queues_its_events           # past_until set -> ingest_calendar_event.delay used, as today
test_a_per_series_rule_still_dates_its_entry_from_the_oldest_event  # first scan, owner's per_series rule
```

- [ ] **Step 2:** Run → FAIL: 0 drafts after the first scan.
- [ ] **Step 3: Implement.** In `_scan_diary`: `store_now=await name_rule_waiting(diary_id)` for `sync_calendar`; set `synced` True when it returns. Inside the existing rules `try`, after `evaluate_due_events`: `pick_past_matches(diary_id, synced=synced)`, then add `run_past_picks(diary_id).entry_ids` to `entry_ids`.
- [ ] **Step 4:** Run the file, `test_scan_counts.py`, `test_scan_retry.py`, `test_calendar_connection.py`, `test_calendar_sync_window.py`, `test_google_disconnect_mid_run.py` and `tests/unit/test_calendar_sync.py` → PASS.
- [ ] **Step 5: Commit** `feat(api): a diary's first scan drafts at most 5 past matches`

### Task 5: A new or changed name, and a handed-over diary

**Files:**
- Modify: `apps/api/app/services/name_rule.py` (`sync_name_rule`), `apps/api/app/workers/tasks.py` (`run_name_rule_task`), `apps/api/app/routers/v1/diaries.py`, `apps/api/app/workers/handover.py`
- Test: `test_name_rule_cap.py`, `test_name_rule_limit.py` (`TestTask`, `TestSavingSettings`), `test_handover.py`

**Interfaces:**
- Produces: `run_name_rule_task(self, diary_id: str)` (the `days` and `until` arguments go); `class ScanRunning(Exception)` in `tasks.py`. `run_name_rule` stays, for the backfill only.

- [ ] **Step 1: Failing tests**

```python
test_a_changed_name_gives_the_newest_five_for_it       # Emma's 5 stay; 30 Zoë matches -> newest 5 Zoë
test_a_retry_adds_none                                 # run the task twice -> 5
test_a_failed_event_is_made_by_the_retry               # exactly the newest 5
test_a_name_saved_before_the_first_scan_chooses_nothing  # no events -> past_until None
test_a_name_added_with_no_match_waits_for_the_next_scan
test_a_name_saved_while_a_scan_runs_waits              # scan_lock set -> ScanRunning, nothing chosen; lock gone -> 5
test_a_new_word_on_a_rule_that_is_off_keeps_its_choice # past_until unchanged
test_the_same_word_keeps_its_choice
# test_handover.py
test_a_handed_over_diary_chooses_again                 # past_until and past_picks None after the hand-over
```

`TestTask` now checks: one call per try, retried on a failed event, on an error and on `ScanRunning`, gives up after 4 tries. `TestSavingSettings` expects `queue.assert_called_once_with(diary["id"])`.

- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3: Implement.** `sync_name_rule`: when the word changes on an enabled rule, set `past_until = past_picks = None`. The task: raise `ScanRunning` if Redis holds `scan_lock:{diary_id}`; else `pick_past_matches(synced=False)`, `run_past_picks`, and raise `NameRuleIncomplete` on failures; any exception → `self.retry(exc=exc)`. `_transfer_one`: clear both columns on the diary's `auto_name` rule. Fix the "No look-back" comment in `restore_diary`.
- [ ] **Step 4:** Run the files above and `test_name_rule.py` → PASS.
- [ ] **Step 5: Commit** `feat(api): a new name, and a new owner, start the 5 again`

### Task 6: The event picker shows the whole month

Found while planning: the picker asks for a 6-week grid but gets only the newest 50 events, so on a busy calendar the older skipped matches would not show.

**Files:**
- Modify: `apps/api/app/routers/v1/calendar_events.py` (`limit` `le=200` → `le=1000`), `apps/web/src/app/diaries/[diaryId]/calendar-pick/page.tsx` (both `list` calls send `limit: 1000`)
- Test: `apps/api/tests/integration/test_name_rule_cap.py`, `apps/web/src/app/diaries/[diaryId]/calendar-pick/__tests__/page.test.tsx`

- [ ] **Step 1: Failing tests:** API `test_the_picker_can_list_a_busy_month` (250 events, `limit=1000` → 250 returned); web `asks for the whole month` (`expect(api.calendarEvents.list).toHaveBeenCalledWith(expect.anything(), expect.objectContaining({ limit: 1000 }))`).
- [ ] **Step 2:** Run both → FAIL (422; missing `limit`).
- [ ] **Step 3: Implement** the two changes.
- [ ] **Step 4:** Run both → PASS.
- [ ] **Step 5: Commit** `fix: the event picker lists the whole month, not the newest 50 events`

### Task 7: Docs and checks

**Files:**
- Modify: `design/06-scan-worker.md` (§ The name rule; step 1 of the ended-events list), `design/02-data-model.md` (§ auto_creation_rules, migration 0029 paragraph with the rollback note), `design/03-api-surface.md` (`limit`), the tracker (row 79), both 2026-12-03 spec Status lines

- [ ] **Step 1:** Write the docs, including "Not covered" above. Rollback note: the previous release ignores the columns, so it has no limit; rules it changes keep their old choice.
- [ ] **Step 2:** Commit `docs: the name rule's 5-draft limit`
- [ ] **Step 3:** `unset COMPOSE_PROJECT_NAME; make test-all` → exit code 0.
- [ ] **Step 4:** With `COMPOSE_PROJECT_NAME=perfect-day`: `make up`, `make migrate`, `make down`, `make up`, `make test-smoke`, `make down` → each exit code 0.
- [ ] **Step 5:** Fresh whole-branch review on the most capable model; fix pass; repeat Steps 3 and 4 if code changed.
- [ ] **Step 6:** Push, open the PR (deferred findings in its body), wait for 12 of 12 checks on the head commit, merge.
- [ ] **Step 7:** Ask Andrew before deploying. At the deploy: database dump first; after it, `SELECT past_until, past_picks FROM auto_creation_rules WHERE source = 'auto_name'` shows NULL for the one live rule, and smoke is 17/17.

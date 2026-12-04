# Name matching and the scan's count Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rules match names across apostrophe styles, combining marks and scripts without spaces (row 77), and a scan stores the events it reads itself so its "entries made" count is right (row 31).

**Architecture:** Row 77 is a text fold and a hand-written word-boundary check in `apps/api/app/workers/rules.py`, plus the end-trim in `name_rule_word` and its web mirror. Row 31 replaces the per-event Celery hand-off in `sync_calendar` with in-process ingest and cancel, falling back to the queue on failure.

**Tech Stack:** Python 3.12 (`unicodedata`, `re`), FastAPI workers and Celery, TypeScript (Jest).

**Spec:** `docs/superpowers/specs/2026-12-04-name-matching-and-scan-count-design.md`

## Global Constraints

- Apostrophe set, folded to `'`: `'` `’` (U+2019) `‘` (U+2018) `‛` (U+201B) `ʼ` (U+02BC) `＇` (U+FF07) `` ` `` (U+0060) `´` (U+00B4).
- Scripts without spaces: Han (CJK unified and compatibility ideographs), Hiragana, Katakana (including half-width), Thai, Lao, Khmer, Myanmar. Korean (Hangul) is not one.
- No new dependency (no `regex` package).
- Migration 0027 is not edited.
- Logs carry the event id and the error class only, never event text or the error message (row 78).
- The name rule's 2-character minimum stays counted in code points.

## Review Focus

1. A rule value with an apostrophe inside `contains` or `equals`, not just `contains_word`: "Ann's party" against "Ann’s party" should match. (Task 1 test.)
2. A Devanagari name followed by another mark in the event, "मीरां", should not match the rule "मीरा". (Task 2 test.)
3. A family name mixing scripts, "李明 Kim", keeps whole-word matching and still matches "李明 Kim's day". (Task 2 test.)
4. One event whose store raises in a scan: it is queued, the scan finishes, and the other events still count. (Task 3 test.)
5. A cancel that raises in a scan: it is queued, and the scan finishes. (Task 3 test.)

---

### Task 1: Apostrophes are one character in every rule comparison

**Files:**
- Modify: `apps/api/app/workers/rules.py` (`tidy` neighbour, `same_as`, `_match_string`)
- Test: `apps/api/tests/unit/test_rule_matcher.py`

**Interfaces:**
- Produces: `fold(text: str) -> str` in `app/workers/rules.py`. It returns `tidy(text).casefold()` with every apostrophe in the set changed to `'`. `_match_string` and `same_as` compare `fold(...)` on both sides.

- [ ] **Step 1: Write the failing tests** in `test_rule_matcher.py`:

```python
@pytest.mark.parametrize("rule, text", [("O'Neil", "Party at O’Neil’s"), ("O’Neil", "party at o'neil's")])
def test_apostrophes_match_both_ways(rule, text):
    assert match_event({"field": "title", "op": "contains_word", "value": rule}, _payload(summary=text))

@pytest.mark.parametrize("ch", ["’", "‘", "‛", "ʼ", "＇", "`", "´"])
def test_every_apostrophe_equals_a_straight_one(ch):
    assert match_event({"field": "title", "op": "equals", "value": "Ann's party"}, _payload(summary=f"Ann{ch}s party"))

def test_contains_with_an_apostrophe():
    assert match_event({"field": "title", "op": "contains", "value": "Ann's"}, _payload(summary="Ann’s party"))

def test_same_as_ignores_apostrophe_style():
    from app.workers.rules import same_as
    leaf = {"field": "title", "op": "contains_word", "value": "o'neil"}
    assert same_as({"field": "title", "op": "contains_word", "value": "O’Neil"}, leaf)
```

(`same_as` receives the leaf value already folded by its callers; check `always_rule.py` and `rule_suggestions.py` build their leaf value with `fold`. If they use `tidy(...).casefold()`, change them to `fold`.)

- [ ] **Step 2: Run them.** `cd apps/api && .venv/bin/pytest tests/unit/test_rule_matcher.py -q`. Expected: the new tests FAIL (no match).
- [ ] **Step 3: Implement `fold`** with `str.translate` over a table built once at import. Use it in `_match_string`, in `same_as` (on the condition's side), and in the callers that build `same_as` leaves.
- [ ] **Step 4: Run** `tests/unit/test_rule_matcher.py tests/unit/test_rule_suggestions.py tests/integration/test_always_rule.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(rules): straight and curly apostrophes match each other (row 77)`.

### Task 2: Marks belong to the word; scripts without spaces match anywhere

**Files:**
- Modify: `apps/api/app/workers/rules.py` (`contains_word` branch of `_match_string`)
- Modify: `apps/api/app/services/name_rule.py` (`name_rule_word` end trim)
- Modify: `apps/web/src/lib/nameRule.ts`
- Test: `apps/api/tests/unit/test_rule_matcher.py`, `apps/api/tests/unit/test_name_rule.py`, `apps/web/src/lib/__tests__/nameRule.test.ts`

**Interfaces:**
- Consumes: `fold` (Task 1).
- Produces, in `rules.py`:
  - `_word_char(ch: str) -> bool`: true when `ch.isalnum()`, or `ch == "_"`, or the Unicode category starts with `"M"`.
  - `_without_spaces(value: str) -> bool`: true when the value has at least one letter and every letter (`isalpha()`) is in a script without spaces. Test the script by the start of `unicodedata.name(ch, "")`: `CJK UNIFIED IDEOGRAPH`, `CJK COMPATIBILITY IDEOGRAPH`, `HIRAGANA`, `KATAKANA`, `HALFWIDTH KATAKANA`, `THAI`, `LAO`, `KHMER`, `MYANMAR`.
  - `contains_word`: if `_without_spaces(value)`, plain `value in field_value`. Otherwise, find each occurrence with `str.find`, and match when neither the character before nor the one after is a `_word_char`.

- [ ] **Step 1: Write the failing tests.**

In `test_rule_matcher.py`:

```python
def _word(value, text):
    return match_event({"field": "title", "op": "contains_word", "value": value}, _payload(summary=text))

def test_a_mark_is_part_of_the_word():
    assert _word("मीरा", "मीरा का दिन")
    assert not _word("मीर", "मीरी का दिन") and not _word("मीर", "मीरा का दिन")
    assert not _word("मीरा", "मीरां का दिन")

def test_names_inside_text_without_spaces():
    assert _word("李明", "今天李明去公园")
    assert _word("さくら", "きょうはさくらとこうえん")

def test_a_mixed_script_name_keeps_whole_words():
    assert _word("李明 Kim", "李明 Kim's day")
    assert not _word("李明 Kim", "李明 Kimberly")

def test_latin_whole_words_unchanged():
    assert not _word("Ann", "Planning")
    assert _word("Ann", "Ann's party")

def test_korean_still_needs_a_whole_word():
    assert not _word("지우", "지우개")
```

In `test_name_rule.py`, add a separate table so the migration-0027 test keeps comparing only the old names:

```python
MARK_NAMES = [
    ("मीरा", "child", "मीरा"),
    ("मी", "child", "मी"),
    ("मीरा!", "child", "मीरा"),
]

@pytest.mark.parametrize(("name", "relation", "word"), MARK_NAMES)
def test_a_mark_at_the_end_stays(name, relation, word):
    assert name_rule_word(name, relation) == word
```

In `nameRule.test.ts`, add the same three rows to a `MARK_NAMES` table with its own `it.each`. Add a comment that it mirrors `MARK_NAMES` in `test_name_rule.py`.

- [ ] **Step 2: Run them.** `.venv/bin/pytest tests/unit/test_rule_matcher.py tests/unit/test_name_rule.py -q` and `cd apps/web && npx jest src/lib/__tests__/nameRule.test.ts`. Expected: the new rows FAIL. `मीरा` gives `मीर` and `मी` gives `None` or `null`, and the Chinese and Japanese sentences don't match.
- [ ] **Step 3: Implement.**
  - `name_rule_word`: trim the end while the last character is neither `isalpha()` nor in a category starting with `"M"`. The start trim is unchanged. Update the docstring ("letters, or a mark at the end").
  - `nameRuleWord`: the end regex becomes `/[^\p{L}\p{M}]+$/u`. Update the doc comment.
  - `rules.py`: the three functions above.
- [ ] **Step 4: Run** the Step 2 commands plus `tests/integration/test_name_rule.py tests/integration/test_migration_0027.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(rules): marks stay in the word; names in scripts without spaces match (row 77)`.

### Task 3: A scan stores and cancels the events it reads itself

**Files:**
- Modify: `apps/api/app/workers/calendar_sync.py` (`sync_calendar`)
- Modify: `apps/api/app/workers/tasks.py` (the `sync_calendar` call: drop `store_now=choosing`; keep `choosing` for `pick_past_matches`)
- Test: create `apps/api/tests/integration/test_scan_count.py`; update `tests/unit/test_calendar_sync.py`, and `tests/integration/test_name_rule_cap.py` `TestScan`

**Interfaces:**
- `sync_calendar(diary_id, access_token, diary_timezone, past_days=None, future_days=None) -> int`. The `store_now` keyword is removed. The return value is unchanged (events read).
- For each event in the window, in order: `await _ingest_calendar_event(event, diary_id, diary_timezone, queue_evaluation=False)`. On an exception: `log.warning("calendar_event_store_failed", event_id=..., error_class=...)`, then `ingest_calendar_event.delay(event, str(diary_id), diary_timezone)`.
- For each cancelled event with an id: `await _cancel_calendar_event(ev["id"], str(diary_id))`. On an exception: `log.warning("calendar_event_cancel_failed", event_id=..., error_class=...)`, then `cancel_calendar_event.delay(...)`.

- [ ] **Step 1: Write the failing tests** in `test_scan_count.py`. Reuse `TestScan`'s harness: copy `_google`, the `scanning` fixture and `_scan` into a shared `tests/integration/scan_harness.py`, and import it in both files.

```python
async def test_a_scan_counts_the_entry_from_an_event_it_just_read(db_session, scanning, rule_matching_swim):
    run, queue = await scan(db_session, scanning, [google(1, title="Swim")])
    assert run.entries_created == 1
    assert queue.ingest.call_count == 0 and queue.evaluate.call_count == 0

async def test_a_future_event_is_stored_by_the_scan(db_session, scanning):
    run, queue = await scan(db_session, scanning, [google(-2)])
    assert queue.ingest.call_count == 0
    assert await stored_ids(db_session, scanning) == {"day--2"}

async def test_an_event_cancelled_in_the_same_read_is_never_drafted(db_session, scanning, rule_matching_swim):
    await scan(db_session, scanning, [google(1, title="Swim", id_="x")])
    run, _ = await scan(db_session, scanning, [{"id": "x", "status": "cancelled"}])
    assert "x" not in await stored_ids(db_session, scanning)

async def test_a_failed_store_is_queued_and_the_rest_still_count(db_session, scanning, rule_matching_swim):
    # patch _ingest_calendar_event to raise for id "bad" and call the real one otherwise
    run, queue = await scan(..., [google(1, title="Swim", id_="bad"), google(2, title="Swim", id_="good")])
    assert [c.args[0]["id"] for c in queue.ingest.call_args_list] == ["bad"]
    assert run.entries_created == 1 and run.status == "success"

async def test_a_failed_cancel_is_queued(db_session, scanning):
    # patch _cancel_calendar_event to raise; patch cancel_calendar_event.delay
    ...
    cancel_delay.assert_called_once_with("x", str(scanning.id))
```

`rule_matching_swim` is an enabled `AutoCreationRule` on the diary: `contains_word` "Swim" on the title, with `created_at` before the events, so the name-rule pick limits don't apply. `stored_ids` returns the diary's `Event.external_id` set. Extend `_scan` to also patch `app.workers.tasks.cancel_calendar_event.delay`.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/integration/test_scan_count.py -q`. Expected: FAIL. `entries_created` is 0, the events are queued, and the future event is not stored.
- [ ] **Step 3: Implement** the Interfaces above. In `test_calendar_sync.py`, the tests that assert `ingest_calendar_event.delay` was called once now assert that `_ingest_calendar_event` was awaited once with `queue_evaluation=False`. The cancelled-event test asserts that `_cancel_calendar_event` was awaited. In `test_name_rule_cap.py`, `test_a_first_scan_of_thirty_matches_drafts_the_newest_five` asserts `queue.event_ids == []` instead of the five future ids, with entries still 5 and the drafted set unchanged.
- [ ] **Step 4: Run** `tests/integration/test_scan_count.py tests/unit/test_calendar_sync.py tests/integration/test_name_rule_cap.py tests/integration/test_calendar_sync_window.py tests/integration/test_scan_retry.py tests/integration/test_google_disconnect_mid_run.py tests/integration/test_backfill_worker.py -q`. Expected: PASS.
- [ ] **Step 5: Time it.** Make a one-off script in the scratchpad, not committed. It runs `_scan_diary` against the test database with 300 fake events (150 past, 150 future, `_fetch_events` patched) and prints the elapsed seconds. Expected: under 30 seconds. Record the figure for the PR body.
- [ ] **Step 6: Commit** `fix(scan): store and cancel read events in the scan so its count is right (row 31)`.

### Task 4: Tracker

**Files:**
- Modify: `POC_PHASE2_TODO.md` (rows 77 and 31)

- [ ] **Step 1:** Set row 77's status to "built on `feat/rows-77-31` (spec `docs/superpowers/specs/2026-12-04-name-matching-and-scan-count-design.md`), not deployed. Known limit: Korean names with an attached ending (지우가) don't match". Set row 31's status to "built on `feat/rows-77-31`, not deployed".
- [ ] **Step 2: Commit** `docs: rows 77 and 31 built`.

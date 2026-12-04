# Switch for the name rule on the new diary page: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (Andrew's usual choice) or superpowers:subagent-driven-development. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On the new diary page, a parent can switch off "Start drafts from my calendar" before the diary is made.

**Architecture:** `POST /v1/diaries` takes one new optional field. The name rule is made as today, on or off. `DiaryForm` shows a switch in create mode only. No migration: a rule that is off, and turned on later, is already handled by `name_picks.pick_past_matches`.

**Tech Stack:** FastAPI, SQLAlchemy, Next.js, Jest, Playwright.

**Spec:** `POC_PHASE2_TODO.md` row 80 (wording and behaviour agreed with Andrew, 2026-12-03). Goal: `design/00-vision.md`. On by default serves "barely touched". The switch costs one more control on the form.

## Global Constraints

- Switch label, exactly: `Start drafts from my calendar`. On by default.
- Text under it, exactly: `When a calendar event mentions "Emma", we'll start a draft for you. You can change this anytime.` with the word the rule looks for (`nameRuleWord`).
- No usable name: no switch, no text.
- Off makes the rule with `enabled: false`. It keeps following the name, and can be turned on from the rules page.
- Turned on before the first calendar scan, it picks past events as usual. Turned on after it, it makes drafts from events that end after that scan, and from at most 5 (3 on Free) past events put in the calendar after it. (Both are today's behaviour; the second part was found while building.)
- Settings page, proposed to Andrew, no switch: `When a calendar event mentions "Emma", we'll start a draft for you. You can change this on the rules page.` Shown only when the rule is on and unedited, as today.
- Colours come from the variables in `globals.css`.
- An older web page that doesn't send the field gets a rule that is on.

## Review Focus

1. The parent switches off, changes or clears the name, then types it again: the switch is still off, and the diary is made with the rule off.
2. The name gives nothing usable ("A", "!!"): no switch, and nothing about the rule is sent.
3. Creating fails (plan limit, no network): the switch keeps its position for the retry.
4. Off, then the first scan runs, then the rule is turned on: no flood of drafts from the past.
5. Keyboard, screen reader, dark mode, a 390 px phone, and a very long name with no spaces.

---

### Task 1: API

**Files:** Modify `apps/api/app/services/name_rule.py`, `apps/api/app/routers/v1/diaries.py`. Test: the existing name rule integration tests file.

**Interfaces:** Produces `DiaryCreate.name_rule_enabled: bool = True` and `sync_name_rule(db, diary, *, enabled: bool = True) -> bool`. `enabled` is used only when the rule is made. `_make` returns `enabled`, so its "an enabled rule was made" meaning holds.

- [ ] **Step 1: Write the failing tests**
  - `test_create_with_the_switch_off`: `name_rule_enabled: false`, subject name `Emma` → one rule, `source` `auto_name`, `enabled` false, name `Events that mention Emma`.
  - `test_create_without_the_field_is_on` and with `true` → `enabled` true.
  - `test_off_without_a_usable_name_makes_no_rule` → no rules.
  - `test_off_follows_a_new_name_and_stays_off`: PATCH subject name `Mia` → condition has `Mia`, `enabled` false, nothing queued.
  - `test_off_makes_no_drafts_then_on_makes_new_ones`: a scan with 10 matching past events → 0 entries; PATCH the rule on; another scan → still 0; a matching event that ends after that → 1 entry.
  - `test_on_before_the_first_scan_picks_the_usual_number`: made off, turned on, first scan with 10 matching past events → 5 entries (Plus).
  - `test_not_a_boolean_is_refused`: `"maybe"` → 422.
- [ ] **Step 2: Run them.** Expected: the first and fourth to sixth fail, because the rule is on.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the name rule, name picks and diaries test files.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(api): a diary can be made with its name rule off`.

### Task 2: Web

**Files:** Modify `apps/web/src/components/DiaryForm.tsx`, `apps/web/src/lib/api.ts`, `apps/web/src/app/globals.css`. Test: `DiaryForm.test.tsx`, both `page.test.tsx` files (new diary, settings), `apps/web/e2e/name-rule.spec.ts`.

**Interfaces:** Consumes `name_rule_enabled`. Produces `DiaryFormValues.name_rule_enabled?: boolean`, sent only in create mode while the switch is shown. The control is `<input type="checkbox" role="switch">` with the label, described by the text (`aria-describedby`), styled as a sliding switch by a `.switch` class.

- [ ] **Step 1: Write the failing Jest tests:** no switch without a usable name; on by default; exact label and text; sends `true`, or `false` after a tap; off survives clearing and retyping the name, and a failed save; nothing sent without a usable name; edit mode has no switch, has the settings text, and never sends the field.
- [ ] **Step 2: Run them.** Expected: FAIL (no switch).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run all of Jest, `tsc` and `eslint`.** Expected: PASS (the colour test included).
- [ ] **Step 5: e2e.** Update the old sentence. Add: switch off with the keyboard (Tab, Space), create, rules page shows `Disabled`, tap Enable, shows `Active`. 390 px with a 100-letter name: no sideways scroll. Light and dark screenshots looked at.
- [ ] **Step 6: Commit** `feat(web): a switch for drafts from the calendar on the new diary page`.

### Task 3: Documents

- [ ] Update `design/03-api-surface.md` (create diary), `design/06-scan-worker.md` § The name rule, and tracker row 80. Search `apps`, `docs` and `design` for `become drafts`; change what describes today's app. Commit `docs: the name rule's switch`.

## Verification before merge

- [ ] One fresh reviewer checks the whole branch; one fix pass.
- [ ] `make test-all`, then the dev-stack check, then 12 GitHub checks, then merge.
- [ ] Ask Andrew before deploying. Afterwards: smoke test, counts unchanged, no errors, and Andrew's phone check (make a diary with the switch off, see the rule as Disabled, then delete the diary).

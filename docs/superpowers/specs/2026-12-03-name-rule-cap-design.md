# The name rule makes at most 5 drafts the first time (row 79) — design

**Date:** 2026-12-03 UTC
**Status:** approved by Andrew, 2026-12-02 evening Pacific ("yes the 5-draft design is right"). Plan approved 2026-12-03 (`docs/superpowers/plans/2026-12-03-name-rule-cap.md`); built on `feat/name-rule-cap`. Deploying needs its own OK.

"Decided" means Andrew said it or approved it in the design he was shown. "Builder" means left to the plan.

## Why

The name rule (row 26 piece 1, live since 2026-12-03 UTC) makes one draft per matching event of the last 30 days, with no cap. A daily "Emma swim class" gives about 30 drafts at once. "A flood of drafts on day one" is an anti-goal of `2026-12-02-automatic-entries-design.md`. This serves point 1 of `design/00-vision.md` (little effort). Cost: some past matches have to be picked by hand.

## Decided

| Situation | Drafts from past events |
|---|---|
| First scan after connecting a calendar | The newest 5 matches from the last 30 days (3 on Free) |
| The diary's name is added or changed | The newest 5 matches for the new name (3 on Free). New capitals are not a new name; going back to a name counts what it already drafted |
| An event happens after that | A draft for each match, as today |
| A backfill, or "Apply to past days" | No limit: the owner asked for it |
| A rule the owner wrote | No limit, as today |

- On Free, 3 instead of 5 (Andrew, 2026-12-03: "yeah make it 3 on Free"). Free includes 5 AI drafts a month, and 5 at once would use the whole month on day one. Plus and Family keep 5.
- Matches that don't make the 5 stay in the event picker, to be added by hand. Later scans don't turn them into drafts.
- A retry or a second scan can't add another 5.
- A deleted draft doesn't free a spot.
- The count is kept in the database, so jobs that run at once share it.

## Non-goals

- A calendar disconnected for weeks and then reconnected can still make many drafts. Left out, and Andrew was told.
- The 30-day look-back does not change.

## Approaches

- **A count in the database (chosen).** Every job that can make a draft sees the same number.
- **A count inside one job.** Rejected: a first scan spreads over many jobs (below), and a retry would start again.
- **A shorter look-back.** Rejected: 7 days of two daily classes is still 14 drafts.

## How it works today (read in the code, 2026-12-03)

- A scan stores events and queues `evaluate_rules_for_event` for each new one that is over (`_ingest_calendar_event`, `apps/api/app/workers/tasks.py`). Two run at once. `evaluate_due_events` at the end of the same scan also takes events not evaluated yet.
- `evaluate_event_against_rules` (`apps/api/app/workers/rules.py`) marks the event evaluated and makes the entry. The name rule is `source = 'auto_name'`.
- A new or changed name queues `run_name_rule_task` (look-back over already evaluated events with no entry). A retry looks again at events with no entry, so without a saved count it would go on past the first 5.
- A backfill calls `sweep_due_events(name_dates=…)` and `run_name_rule`. The sweep also takes waiting events outside its dates.

## For the plan (builder)

- **What "past" means.** The rule can be made long before a calendar is connected. If past means "before the rule was made", 30 daily events after it would still flood in on connecting. The boundary has to allow for the first scan.
- **The newest 5 exactly.** Two jobs run at once, so order of handling is only roughly newest first. Settle how the 5 are chosen so that the result is exact.
- **Oldest-first diaries.** A diary with an enabled `per_series` rule handles events oldest first (`oldest_first`); the 5 must still be the newest.
- **Events another rule also matches.** They get their entry from that rule. Whether they use a spot is for the plan to say.
- **An event that fails** must not use a spot, and must not let a sixth in when it is tried again.
- **Waiting events outside a backfill's dates** keep the cap.
- **"Scan" with a chosen "Past days"** must not lift it.
- **Existing diaries at the deploy.** One already scanned must not lose drafts it would get today; one whose calendar isn't connected yet should get the cap. A migration (0029 is the next free number) must work with the release before it, for a rollback.
- **The event picker.** Check that a skipped match really shows there.

## Verify

- 30 matches on a first scan give exactly the newest 5 drafts: with overlapping jobs, a failed job, a retry, and a second scan.
- The other 25 are in the event picker, and adding one by hand works.
- A matching event the next day becomes a draft.
- A name change gives the newest 5 for the new name, and a retry adds none.
- A deleted draft doesn't free a spot.
- A backfill, "Apply to past days" and a rule the owner wrote are not capped.
- `make test-all`, then the dev-stack check, then 12 of 12 CI checks.

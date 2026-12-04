# Automatic entries with no rule-writing (row 26) — design

**Date:** 2026-12-02
**Status:** approved by Andrew, 2026-12-02, after a reviewer checked it against the code. Piece 1 is live (PR #108, 2026-12-03 UTC; phone-checked 2026-12-03). Piece 2 is live (PR #112, 2026-12-03; tested by Andrew 2026-12-03). Piece 3 is live (PR #113, 2026-12-03); Andrew's phone check is open.

"Decided" means Andrew said it. "My call" means Claude chose it and Andrew can change it.

## Why

Today a parent who connects a calendar gets no entries until they build a filter on the rules screen. The goal (`design/00-vision.md`) is a diary the parent barely touches.

- **Point 1, little effort:** matching events become drafts with nothing to set up.
- **Point 3, private:** nothing new goes to the AI unless the owner taps a button, and then only event titles and places.
- **Point 4, true:** entries stay drafts, written from the calendar event as today.

Andrew's data is not evidence of how people use the app (Andrew, 2026-12-02), so nothing here rests on it.

## Approaches

| Way | Good | Bad |
|---|---|---|
| A. A rule made from the person's name | Simple, free | Misses "Soccer practice" |
| **B. A, plus a question after a manual pick (chosen)** | Improves with use, free, visible | One tap now and then |
| C. The AI reads every event and decides | Could catch the most on day one | Costs money, sends private events to the AI, hard to see or change |

**Decided:** B, plus an opt-in "Generate rules with AI" button. It gives some of C's help only to people who ask. Rules stay visible and editable, which also leaves a home for the planned per-rule sharing choice (`docs/handoff/2026-11-20-diary-sharing.md`, decision 4).

## Goals

- A new diary with a name and a connected calendar gets drafts without the rules screen.
- Every automatic rule shows where it came from and can be edited, turned off or deleted.
- The AI's help in choosing events is opt-in. (The AI still writes the drafts, as today.)

## Non-goals

- Choosing which Google calendars are read. Only the main calendar is read today: `diary_calendar_filters` has no screen or endpoint. Tracker row 76.
- Publishing or sharing anything automatically.
- Changing rules people already wrote. Their results must stay the same, except for the spacing fix.

## Anti-goals

- A flood of drafts on day one.
- A rule the parent can't find or undo.
- A deleted automatic rule coming back.

---

## Piece 1: the name rule and the matching fixes

### The name rule

**Decided**
- A diary with a name starts with one rule that looks for that name in an event's title or description.
- Whole words only: "Ann" doesn't match "Planning" but does match "Ann's".
- It uses the first name: "Emma Rose" looks for "Emma".
- The owner can edit, turn off or delete it. Deleted means it never comes back.
- If the diary's name for the person changes, the rule follows, unless the owner edited its conditions.
- No name, no rule. The app asks for a name instead.
- An existing diary gets the rule only if it has a name and no rules.
- It looks back **30 days**. Older matches are left alone.

**My calls**
- **Family diaries use the whole name.** The first word of "The Lasses" is "The". Other diary types use the first word.
- A name shorter than 2 letters makes no rule.
- A name that is also a common word ("Will", "May") will match ordinary events. The app can't tell the difference. The new-diary form and the diary settings form therefore show what will be looked for, under the name field: *New calendar events with "Emma" in the title or description become drafts.* (Reworded by row 80, 2026-12-03, which also put a switch on the new diary page.) In settings the sentence shows only while the name rule exists, is on and hasn't been edited.
- Changing the rule's title or turning it off isn't "editing its conditions". The rule still follows a name change and keeps its on/off state.
- Clearing the name leaves the rule as it is.
- Adding a name later makes the rule only if the diary never had one and has no rules (since piece 2, rules made by "Always add ...?" don't count).
- If a name change leaves nothing usable (under 2 letters), the rule stays as it is.
- The rules page shows a link to the diary settings when the diary has no name and no rules (or only "Always add ...?" rules): *Add a name in settings, and events that mention it become drafts by themselves.*
- Hand-over: the rule goes with the diary, as rules do today.

### The 30-day limit

**My calls**
- The limit is checked when an event is evaluated: the name rule doesn't match an event that ended more than 30 days ago. An event with no end uses its start. Other rules are unaffected.
- An event skipped for age still counts as evaluated, as today. It stays in the event picker.
- "Apply to past days" on the name rule ignores the limit. Applying a **different** rule doesn't lift it: today that button runs every rule (`_apply_rule_backfill`), and it must not make 90 days of name entries.
- A Plus or Family backfill the owner starts reaches past 30 days, inside the dates it was given. It asked for the past. Most of those events were already evaluated by an earlier scan, so the backfill also runs **the name rule alone** over the stored events in those dates that have no entry. Rules the owner wrote are not run again on them. Waiting events outside those dates keep the limit.
- "Scan" with a chosen "Past days" does **not** lift the limit. Its box starts at 90, which would be the flood on day one.
- **A name added or changed later** also looks back 30 days, once, with the name rule alone. Without this, adding a name would do nothing until the next event ends. Entries the old name made stay.
- The once-only look-back and the backfill share one job: run the name rule alone over stored events in a date range that have ended and have no entry. An event whose draft is in the trash still has its entry, so it stays skipped.
- The limit stays if the owner edits the name rule. It belongs to the rule, not its conditions.
- Existing diaries that get the rule: from now on. Their old events are already evaluated.
- On a first scan, events are handed over newest first (Google returns oldest first). The sweep of waiting events (`evaluate_due_events`) and the look-back job also go newest first. On Free, the month's 5 AI drafts then go to roughly the newest events. Further matches become plain event lists, as today.

**As built, 2026-12-02**
- The order has one exception. In a diary with an enabled rule set to one entry per series (`recurring: per_series`), events go oldest first, because a series entry takes its date from the first event handled.
- "In the dates" means the event overlaps them: `occurred_at < end` and (`ends_at > start` or `occurred_at >= start`). An event that only touches the start is out. Days are UTC.
- If the look-back fails on some events, it is tried up to four times, then logged.

### Matching fixes

**Decided:** capitals never matter, and a stray space never breaks a match.

- **Capitals:** tested on the live site 2026-12-02; already ignored. The unused `case_sensitive` option is removed from matching, the form and the API type. A value stored in an old rule is ignored. All live rules have it off.
- **Spaces:** spaces at the ends are dropped and runs of spaces count as one, in both the rule's value and the event's text, at match time. Saved rules get their values trimmed. A value of only spaces is refused (422).
- **New choice "contains the word"** (`contains_word`) in the rule form, next to contains, equals and does not contain. It works for phrases too. Letters in any alphabet count as letters.

### Labels

- `auto_creation_rules.source`: `user` (default), `auto_name`, `auto_learned`, `ai`.
- The rules page shows **Auto-created** for `auto_name` and `auto_learned`, **AI-suggested** for `ai`, nothing for `user`. The label stays after an edit.
- `auto_creation_rules.conditions_edited_at`: set when the owner saves changed conditions. This is what stops the name rule following the name.
- `diaries.name_rule_made_at`: set when the name rule is made. Never cleared, so a deleted rule stays deleted. The migration also sets it on diaries that already have rules.

### Migration

0027 adds the three columns and makes the rule for diaries that qualify (not deleted, has a name, no rules). It works with the previous release, because a rollback keeps the new database: the old code never matches `contains_word`, so the rule does nothing.

---

## Piece 2: "Always add events like this?"

**Decided:** when the owner picks an event by hand, the app asks, and one tap makes a rule marked Auto-created.

**My calls**
- The question is a small card on the entry page opened by the pick: *Always add "Soccer practice"?* with **Yes, always** and **No**.
- The rule is: title equals the event's title. Equal is safer than contains: picking "Dentist" shouldn't add everyone's "Dentist for …".
- It works from now on, like a rule written by hand.
- One entry per event and per day, the same defaults as the rule form.
- Not asked when the title is empty, when any rule (on or off) already matches the event, or when the diary is read-only. (Changed by row 80, 2026-12-03: a rule that is off stops the question only when it is the very rule a Yes would make.)
- "No" and ignoring it do the same thing: nothing is saved. Picking the same title later asks again.
- After Yes: *Added. You can change it on the rules page*, with a link.

**As built, 2026-12-03** (plan: `docs/superpowers/plans/2026-12-03-always-add.md`)
- The server decides whether to ask and makes the rule, at `/v1/entries/{id}/always-rule`. The page never sends `source`.
- The rule is named *Events called Soccer practice*.
- Yes sends the title the card showed. If the event was renamed meanwhile, no rule is made and the card asks about the new title.
- Reloading the page after "No" asks again.
- On a plan with a monthly AI limit (Free), the card also says: *Each new entry uses 1 of your 5 AI drafts a month.* (Andrew, 2026-12-03). The rule itself has no limit.
- These rules don't stop a diary from getting its name rule later (Andrew, 2026-12-03).

---

## Piece 3: "Generate rules with AI"

**Decided**
- A button on the rules page. Nothing for this goes to the AI until the owner taps it.
- It learns from published entries. It sends the calendar events behind them, not the entries' text.
- A pop-up lists suggestions. The owner adds or skips each one. Nothing is saved without **Add**.

**My calls (shown to Andrew, not objected to)**
- Sent: each event's title and place. Never sent: entry text, guests, descriptions, existing rules.
- Needs at least 3 published entries made from calendar events. Until then the button is gray and says why.
- Owner only. Doesn't use Free's 5 AI drafts. 5 tries per owner per day on every plan.
- Never suggests a rule the diary already has.
- Each suggestion shows a plain sentence, how many events it would have matched in the last 90 days, and up to 3 examples.
- Added rules are marked AI-suggested.

**My calls (new here)**
- **What is sent:** the newest 100 distinct title-and-place pairs from Google Calendar events attached to this diary's published, undeleted entries, without events a rule that is on already catches (added 2026-12-03, Andrew agreed), each field cut to 200 characters, and wrapped as data the way drafts are (`design/04-llm-integration.md`, Prompt-injection defenses).
- **What may come back:** at most 5 suggestions. Each is one condition: title or location; "contains the word" or "equals"; a value of 2 to 100 characters.
- **The app checks each one** before showing it: the shape, that the value matches at least one event that was sent, that it matches at least one of the diary's stored events that ended in the last 90 days (the same set the count uses), that no rule (on or off) has the same condition, and that no single rule that is on already matches all of those 90-day events (2026-12-03: a rule that is off makes no drafts, so it hides only the same suggestion). Failures are dropped without a message.
- **Nothing left:** *No new rules to suggest right now.*
- **Adding:** the normal create-rule call, with `source` set to `ai`. The API accepts `user` or `ai` from the page when a rule is created (decided in piece 3's plan). Only the server sets `auto_name` and `auto_learned`. A suggestion works from now on.
- **The call:** one web request, with a 60-second limit and no database connection held while waiting. The same providers as drafts, Gemini as the fallback. If it fails: *Couldn't get suggestions. Try again.*
- **The daily count** is kept in Redis, per owner per UTC day. A try that fails before an answer isn't counted. If Redis is down the button reports the failure, because the cap is what limits the cost.
- **Read-only diary:** button off, as for other rule changes.
- **Suggestions aren't stored.** Closing the pop-up loses them. Skips aren't remembered.
- **Logs** hold counts, tokens and model only, never titles or places.

---

## Order

Three pieces, each its own PR and deploy: 1, 2, 3. Piece 1 alone closes the main gap. Pieces 2 and 3 need its columns and `contains_word`.

## Verify

**Piece 1**
- Tests: whole-word matches ("Ann" / "Planning" / "Ann's" / accents); capitals; extra spaces; each way the rule is made or not made; follow, edit, delete and re-add of the name; the 30-day edge; that Apply and backfill lift it only as above, and "Scan" with past days doesn't; a backfill over days already scanned makes name entries and none from other rules; adding or changing a name looks back 30 days once; a trashed draft isn't made again; newest first; existing rules give the same results before and after.
- The migration runs on a copy with all four kinds of diary: named with rules, named without, unnamed, deleted.
- By hand on dev: make a diary about a child, connect Calendar, scan, and get drafts for the last 30 days only, without opening the rules page.
- Live after deploy: diaries with rules have the same rules as before; those that qualify have one.

**Piece 2**
- Tests: the question shows and hides in each case above; Yes makes exactly one rule; two quick taps make one rule.
- By hand: pick "Soccer practice", tap Yes, and the next one becomes a draft after it ends.

**Piece 3**
- Tests with a fake AI: nothing is sent before the tap; the request holds only titles and places; bad, invented, duplicate and too-long suggestions are dropped; the 5-a-day cap; owner only; Skip saves nothing.
- `make test-live` with a made-up set of events. Measure and record the cost per tap.
- Logs checked for titles after a run: none.

Each piece: `make test-all`, then the dev-stack check; both CI rounds pass before merging; Andrew's phone check after the deploy.

## Documents to update

`design/06-scan-worker.md`, `design/02-data-model.md`, `design/03-api-surface.md`, `design/04-llm-integration.md`, `design/08-security-privacy.md`, `design/THREATMODEL.md` (a second place calendar text reaches the AI), `COMPETITION.md` if its automation row changes, and tracker row 26.

## Left to the builder

Function and file names, the prompt's wording, the layout of the card and the pop-up (existing styles), and how the Redis counter is written.

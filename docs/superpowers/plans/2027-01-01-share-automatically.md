# Share automatically: implementation plan (row 169, step 2)

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. One fresh reviewer at the end. Steps use checkboxes.

**Goal:** a rule can say "share automatically": a draft it made goes to the family 24 hours after the parent adds a photo, unless something holds it back or somebody stops it.

**Architecture:** one service, `app/services/self_share.py`, decides whether a draft may share itself and why not. A Celery task runs every 5 minutes, starts or clears clocks, and publishes through the same function as the Publish button. The pages and the bell read the same service and table.

**Tech stack:** FastAPI, SQLAlchemy, Alembic, Celery beat, Next.js. No new packages.

**Spec:** `docs/superpowers/specs/2027-01-01-self-sharing-entries-design.md` (approved by Andrew, 2027-01-01). Step 3, the phone notice, is not in this plan.

## Global constraints

- The setting starts as "Ask me to share" for every rule, old and new. Nothing shares itself until an owner chooses it.
- Exactly 24 hours, never early. Late by up to about 10 minutes is fine.
- Viewers never learn of a draft, a clock or a bell line.
- `published_by_user_id` stays empty when an entry shares itself.
- Logs hold ids and reasons, never a title, a word or a name.
- Nothing is pushed, merged or deployed without Andrew's yes.

## Names

- Rule options (JSONB): `sharing` = `"draft" | "ask" | "auto"`, `sharing_since` = ISO time it became `auto`. In the API a field of its own, `sharing`, on `RuleOut`, `RuleCreate` and `RulePatch`, and never inside `options`: a page opened before the release sends `options` back without it, and must not reset it.
- Table `entry_self_shares` (migration 0089): `entry_id` PK (cascade), `version` text, `shares_at`, `started_at`, `stopped_at`, `stopped_by_user_id` (set null), `shared_at`, `shared_with` int.
- Reasons a draft waits, first match wins: `kept`, `older`, `read_only`, `private`, `event_gone`, `nobody`, `tagged`, `writing`, `no_story`, `words`, `suggestion`, `no_photo`. `no_photo` is last, so "Add a photo" only shows when a photo is all that is missing.
- `SelfShareOut`: `state` = `"off" | "waiting" | "scheduled"`, `reason`, `shares_at` (null until the clock has started for what the draft says now), `people`.

## Review focus

- A draft edited, stopped or published in the same second as the task runs: it must not go out changed or stopped.
- A draft put in the trash and restored after its time passed: a new 24 hours, not at once.
- A rule switched to automatic with 11 old drafts waiting: none goes out, ever.
- A rule page left open from before the release: saving it must not change the sharing setting.
- A diary handed to a new owner: they never chose automatic, so its rules go back to "ask".

---

### Task 1: The setting on a rule (API)

**Files:** `app/routers/v1/rules.py`, `app/services/self_share.py` (new: `sharing_of(rule) -> "draft"|"ask"|"auto"`, `set_sharing(rule, value, now)`), `app/workers/handover.py`; tests `tests/integration/test_rule_sharing.py`.

- [ ] Tests first: a new rule answers `sharing: "ask"`; PATCH `{"sharing": "auto"}` stores it with a time and `options` in the answer has neither key; PATCH with `options` only keeps `auto` and its time; saving `auto` again keeps the first time; `auto` to `ask` and back sets a new time; another value is 422; an editor gets 403; handing the diary over turns `auto` into `ask` and leaves `draft`.
- [ ] See them fail, build, see them pass, commit.

### Task 2: The table and the one decision

**Files:** model `EntrySelfShare`, `alembic/versions/0089_entry_self_shares.py`, `app/services/export/coverage.py` (left out: ours), `app/services/self_share.py`: `async def states(db, diary, entries) -> dict[uuid.UUID, SelfShareOut]`; tests `tests/integration/test_self_share_rules.py`.

- [ ] Tests first: one ready draft is `scheduled`; then one test per reason, each changing a single thing. Also: two rules, the careful one wins (`off`); a rule turned off counts as ask; a handmade or calendar-picked entry is `off`; a photo added by a viewer or by somebody no longer in the diary doesn't count; a deleted photo doesn't count; an unread calendar event counts as private.
- [ ] Fail, build, pass. Migration up, down and up again. Commit.

### Task 3: The clock and the sharing

**Files:** `app/services/draft_review.py` (`finish_draft(entry, status, by, now)`, moved out of the Publish endpoint and used by it), `app/services/self_share.py` (`due_for_a_look(db) -> list[uuid.UUID]`, `async def look_at(db, entry_id, now) -> "started"|"cleared"|"shared"|None`), `app/workers/beat_tasks.py` (`share_entries`), `app/workers/celery_app.py` (every 300 s, expires 290); tests `tests/integration/test_self_share_clock.py`.

- [ ] Tests first, with a passed-in `now`: starts at 24 h; not shared at 23 h 59 min; shared at 24 h with the same result as Publish, no publisher, and the number of people stored; an edit, a photo or a tag starts a full new 24 h; the place and the weather don't; a condition that stops being true clears the clock, and when it is true again a full 24 h starts; trash and restore after the time passed doesn't share at once; a stopped or published entry is left alone; one failing entry doesn't stop the others; a stop that commits while the task waits for the lock wins.
- [ ] Fail, build, pass, commit.

### Task 4: Stopping, unpublishing and a restore

**Files:** `app/routers/v1/entries.py` (`POST /entries/{id}/self-share/stop`; `unpublish` also stops), `app/services/self_share.py` (`stop(db, entry_id, by, now)`, `stop_all(db, now)`), `app/services/deletion_replay.py` (`apply`, when `after_restore`, with and without the list).

- [ ] Tests first: owner and editor can stop, a viewer gets 404; a shared entry answers 409 `already_shared`; an unpublished entry never shares itself again, however it was published; after a restore every rule-made draft is stopped, also one with no clock.
- [ ] Fail, build, pass, commit.

### Task 5: What the API tells the pages, and the bell

**Files:** `app/routers/v1/entries.py` and `draft_review.py` (`EntryOut.self_share` on the list, the single GET and the drafts to review; `GET /entries/{id}/self-share`), `app/services/new_drafts.py` ("keep as draft" is left out), `app/services/bell.py` (kinds `self_share` and `self_shared`, fields `shares_at`, `people`; behind `notify_diary`), the two privacy guards' lists.

- [ ] `GET /v1/self-shares`: every running clock in the diaries the person may edit, soonest first (entry id and title, diary id and name, `shares_at`, `people`). Empty for a viewer.
- [ ] Tests first: the field for owner and editor, absent for a viewer and a tagged friend; "keep as draft" is in neither the bell nor "Draft (3)"; the two bell lines for owner and editor, never a viewer, gone when stopped; an edit changes the time on the line without making it new again; the bell's count matches its lines.
- [ ] Fail, build, pass, commit.

### Task 6: The pages

**Files:** `src/lib/api.ts`, `src/lib/selfShare.ts` (wording), `src/components/SelfShareLine.tsx`, `src/components/AddedToDraft.tsx`, `RuleForm.tsx` and both rule pages, rules list, diary page, `DraftCard.tsx`, entry page, `GuestPhotoCard.tsx`, `SentPhotoCard.tsx`, `photo-inbox/page.tsx`, `PhotoLibrary.tsx`, `lib/talk.ts`, `Bell.tsx`, with tests beside them.

- [ ] Rule form: the three choices, with the spec's exact words, "Ask me to share" chosen.
- [ ] Line on a draft: "Shares with 2 people tomorrow at 4:10 PM" with "Keep as draft"; "in about 24 hours" until the clock's time is known; otherwise the reason in one sentence. "Share now" on the diary page; on the review and entry pages the Publish button is that button.
- [ ] The banner (`SharingSoon.tsx`) at the top of the diary list, the diary's page on every tab, and the Feed: one line per entry with its time, "Read it" and "Keep as draft"; more than three fold into "and 2 more". The draft's badge says "Shares itself …" in its own colour, in light and dark (Andrew, 2027-01-01: "very clear and obvious").
- [ ] After adding a photo in the library or the photo inbox, the story, the time and "Keep as draft" show right there. On the entry page the line sits under "Add photos", above the story.
- [ ] Jest, lint and types pass. Commit.

### Task 7: What we promise, and the documents

**Files:** `aiPage.ts`, `HomePage.tsx`, `agentMarkdown.ts`, `CLAUDE.md`, `README.md`, `design/02`, `03`, `04`, `06`, `07`, `08`, `THREATMODEL.md`, and a line in row 150's notes that automatic photos must not start the clock.

- [ ] No text still says that a person reads every entry first. Tests for the new words. Commit.

### Task 8: Check the whole

- [ ] One browser test: an owner turns the setting on, adds a photo, sees the story and the time, and keeps the draft.
- [ ] API unit tests, the new integration files and those touching rules, entries, the bell, restores and the export; all web tests; lint and types.
- [ ] One fresh reviewer over the whole branch, then one round of fixes.
- [ ] Report to Andrew. Then ask, separately: push and draft pull request; full local run and restart check; merge and deploy.
- [ ] After a deploy: one entry in a test diary goes out after 24 hours and a second test account gets it once.

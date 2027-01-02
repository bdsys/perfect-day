# Scan / Automation Worker

## Layout

Celery + Redis. Beat scheduler triggers periodic dispatch tasks; workers process them. Celery `group`/`chain` for fan-out.

**Worker placement (hybrid deployment):** in the hybrid topology (NUC + CX21 cloud edge), the Celery worker and beat scheduler stay on the NUC. This is required because: (1) all task writes go to the Postgres primary, which is on the NUC; (2) photo ingestion writes encrypted chunks to Cloudflare R2 and must update `photos.dek_ciphertext` in the primary; (3) LLM generation reads photo DEKs via `master_secret`, which is only on the NUC in default mode. The CX21 hosts only the API public ingress and read-replica — no Celery worker runs there. See `deploy/hybrid.md` for the full hybrid topology.

```
Celery Beat (master scheduler)
  ├── every 5 min:  dispatch_due_scans()
  ├── every 6 hours: sweep_orphaned_photos()
  ├── every 1 hour:  process_hard_deletes()   (account/diary grace expirations)
  ├── every 5 min:  share_entries()          (row 169: drafts that share themselves, § Entries that share themselves)
  ├── every 10 min:  retry_ai_catch_up()      (drafts skipped before the owner agreed to the AI)
  └── every 1 hour:  cleanup_expired_invites_and_magic_links()

Celery Worker pool
  ├── scan_diary(diary_id)
  ├── ingest_calendar_event(event_id)
  ├── ingest_photo(photo_id)
  ├── group_events_into_entries(diary_id, scan_run_id)
  ├── generate_entry_draft(entry_id)            (see 04-llm-integration.md)
  ├── notify_draft_ready(entry_id)              (see 07-notifications.md)
  ├── render_export(job_id)                     (deferred)
  └── delete_user_hard(user_id)                 (see 08-security-privacy.md)
```

## Beat dispatch

`dispatch_due_scans()` runs every **5 minutes**. Enqueues `scan_diary(diary_id)` for each diary whose `next_scan_after <= now()`. Worst-case dispatch latency for a 60-minute scan interval is 65 minutes (scan interval + up to one dispatch cycle). This is acceptable; document it so on-call isn't surprised when "1 hour" scans arrive up to 65 minutes apart.

## Scan loop

```
scan_diary(diary_id):
  1. Acquire Redis lock `scan_lock:{diary_id}` with **30-min TTL** plus a heartbeat thread inside the task that renews the lock every 5 minutes. If the worker crashes, the TTL self-releases. If the scan legitimately runs longer than 30 minutes, the heartbeat keeps the lock held. (The previous 10-min TTL was shorter than the worst-case scan duration and could double-trigger LLM generation.)
  2. Load diary + scan_jobs row. Bail if scan_enabled=false (unless
     the owner pressed "Scan now": the switch is for automatic scans) or
     next_scan_after > now() (backoff still active).
  3. Open scan_runs row (status=running).
  4. For each enabled source (silently skipped if scope absent per OAuth doc):
       a. Each calendar the diary reads (diary_calendar_filters; none: the main
          one) via incremental sync, with its own Google syncToken. Normalize each
          event into events row (source='google_calendar', calendar_id,
          external_id=google_event_id) with payload jsonb. Then apply the
          cancellations of all of them, then save the tokens.
       b. Photos via Google Photos API mediaItems list, date-range + metadata-first
          filter. New photos: insert photos row + queue ingest_photo
          (download bytes, thumbnail, upload to Garage). Update last_photos_cursor.
  5. group_events_into_entries(diary_id, scan_run_id).
  6. For each new/updated draft Entry: queue generate_entry_draft(entry_id).
  7. Update scan_jobs.last_scan_*; close scan_runs row.
  8. next_scan_after = now() + scan_interval_minutes. After a transient calendar
     failure, consecutive_failures += 1 and next_scan_after = now() +
     min(60 * 2 ** consecutive_failures seconds, scan interval); the retry
     happens at the next 5-minute dispatch tick. A disconnected calendar
     does not count as a failure. scan_runs records triggered_by.
  9. Release lock.
```

## From calendar event to entry

Built 2026-11-11 as follow-up 25.1; the decisions are in [`docs/superpowers/specs/2026-11-11-code-review-decisions-design.md`](../docs/superpowers/specs/2026-11-11-code-review-decisions-design.md) section 1 and the build notes in [`docs/superpowers/plans/2026-11-11-scan-and-rules-ended-events.md`](../docs/superpowers/plans/2026-11-11-scan-and-rules-ended-events.md).

Entries come from three places: auto-creation rules, the event picker, and manual creation. The scan itself never creates an entry.

**Stored for every event** (`events` table): `occurred_at` (start), `ends_at`, and `rules_evaluated_at`. An all-day event runs from local midnight to local midnight in the diary's timezone. An event with no `ends_at` (non-calendar sources) counts as over.

**An entry is only created once the event has ended.**

1. Ingest (`_ingest_calendar_event`) stores or updates the event. A new event that is already over is sent to the rules straight away. A future event is stored and nothing else happens. A scan is different while the name rule may still choose past events (see [The name rule](#the-name-rule)): it stores every event that has started itself, and step 2 runs the rules on them.
2. Each scan then calls `evaluate_due_events`, which runs the rules over every stored event that is unattached, not yet evaluated, and now over. With hourly scans an entry appears up to one scan interval after the event ends. The scan's `entries_created` counts only the entries this step creates. Events the scan has just fetched are evaluated later by Celery, so they are not in that count (known gap, C-11).
3. Rules run once per event. `rules_evaluated_at` is set whether or not anything matched, so a rule created later does not sweep up old events. "Apply to past N days" on the rules page is the explicit way to do that, and it also skips events that have not ended.

**One entry per event** (`evaluate_event_against_rules`). All enabled rules are checked, oldest first (`created_at`, then `id`). Every matching rule is recorded against the entry (`entry_rule_matches`). When they disagree about grouping, the oldest matching rule decides:

| Rule options | Grouping |
|---|---|
| `recurring: per_series`, event is part of a series | one entry for the whole series, tracked by a `rule_series_claims` row |
| `multi_day: spanning` | joins an existing rule-created entry with exactly the same date range, else a new entry with that range |
| otherwise | a new single-day entry |

A rule that matches but does not decide creates no series claim. There is no ordering control in the UI.

**Several calendars** (row 76). Each is read by itself: one that fails or is gone is marked on its `diary_calendar_filters` row, the rest are read, and the run is `partial`. A 401, or nothing read, fails the scan. Turning one off deletes its events that are on no entry, and its sync token (`calendar_choice.forget_turned_off`; Andrew, 2026-12-24). An entry keeps its events, a draft and one in the trash too, and a copy in a calendar that is on is an event of its own. A scan that was reading it stores nothing more of it; what slipped through goes at the end of the next scan, and is skipped until then (`calendar_choice.turned_on`). Ticked again, it is read whole, also when that happens in the middle of a scan. Within a day of its last read no rule gets another turn at its past.

A calendar ticked later has `choose_past` until its past events had their turn. The name rule's 5 (3 on Free) past events are a total over all calendars (`name_picks.pick_from_new_calendars`). Any other rule makes at most as many drafts, the newest, from each such calendar's past, that is the 90 days a scan reads (`name_picks.pick_for_own_rules`; Andrew, 2026-12-24); a series or a date range that shares one entry counts once. "Apply to past days" and a backfill of days not read before take them all. While one calendar fails, a first choice waits for up to two more scans.

**Private events.** `rules.match_event` is false for an event marked private in Google (`payload.visibility`), so no automatic path makes an entry from it; it stays in the picker. An event stored before the mark was kept (migration 0058) has none until its calendar is read again, and is held back the same way (`private_events.is_unread`), unevaluated, so the rules get their turn then. A scan that finds one in the days it covers reads that calendar whole, whatever its token: that is what happens after a rollback and a new upgrade. If Google no longer has the event it becomes `unknown`: still held back, not asked about again. One marked private later keeps its draft, and `_generate_draft` leaves it out of automatic redrafts.

**Cancellations** (`cancel_calendar_event`). Google reports a deleted event as `status: cancelled`, in an incremental sync with only its id. An event moved to another calendar arrives the same way, plus a new event there: if a copy of the happening is stored, it takes the entry over first (row 56). The event row is always deleted. What happens to its entry:

| Entry | Result |
|---|---|
| none | nothing else |
| untouched AI draft made by a rule, no other events | moved to trash; its series claim is deleted |
| untouched AI draft made by a rule, other events remain | kept and redrafted |
| edited by a person, published, or made from the picker | left exactly as it is |

"Untouched AI draft" means `status = 'draft'` and `body_source` is `llm` or `fallback`. Editing the title or body in the app sets `body_source = 'user'`.

**Reschedules.** Re-ingesting an event updates its stored times. If it now ends in the future, the same table applies except the event row is kept, and it is evaluated again after its new end.

**The event picker** lists only unattached events that have ended; `POST .../entries/from-event` refuses a future event with `409 event_not_ended`.

**Photos** (item 14, not built): the earlier plan grouped photos into entries by `taken_at` within the entry's date range or within 3 days of it, narrowest range first, ties broken by `entry_date`, `created_at`, `id`. Item 14 needs a redesign around the Photos Picker API before any of that is built.

### The name rule

Built 2026-12-02 on branch `feat/name-rule` (piece 1 of [`docs/superpowers/specs/2026-12-02-automatic-entries-design.md`](../docs/superpowers/specs/2026-12-02-automatic-entries-design.md)). Code: `services/name_rule.py`, `workers/rules.py`, `workers/tasks.py`.

A diary with a name has one rule, `source = 'auto_name'`, titled "Events that mention <word>". It matches when the title or the description contains the word, as a whole word (`contains_word`). Options are `per_instance` and `per_day`.

- **The word.** For a `family` diary, the whole name with spaces tidied. For any other diary, the first word. Characters that are not letters are dropped from both ends. Under 2 characters means no rule.
- **Made once.** `diaries.name_rule_made_at` is set when it is made, so a rule the owner deleted does not come back. A diary that already has a rule never gets one; rules made by "Always add ...?" (`auto_learned`) don't count.
- **When it is made or updated.** When a diary is created, on every diary PATCH that sends `subject_name` or `subject_relation`, changed or not, and when a diary is restored from the trash. When nothing is missing or behind, this changes nothing. An unchanged save puts right a diary that was named or renamed under the previous release. Restoring covers a diary that was in the trash when migration 0027 ran.
- **The switch** (row 80). The new diary page has "Start drafts from my calendar", on by default. Its text says what it does, on or off, and that it can be changed on the rules page. Off makes the rule turned off (`name_rule_enabled: false`). It follows the name and can be turned on from the rules page. Turned on before the first scan, it chooses past events as usual. Turned on after it, past events already stored stay out, and past events put in the calendar later can still take the free spots below. The settings page has no switch. Off is saved only when the diary is made with a name that gives a rule: a name added later makes the rule on.
- **Follows the name** until the owner saves changed conditions (`conditions_edited_at`). A rename keeps the rule's on/off state. A name that gives no word leaves the rule as it is.
- **30-day limit.** `NAME_RULE_DAYS = 30`. The name rule skips an event that ended more than 30 days ago (an event with no end uses its start). Other rules have no such limit. A skipped event still counts as evaluated.
- **5 past events at most, 3 on Free** (row 79, `workers/name_picks.py`, `PlanLimits.name_rule_past_drafts`). The rule makes drafts from the newest 5 past matches (3 on Free) of the last 30 days, chosen once. Free has fewer so that the month's 5 AI drafts are not all used by the first scan. The owner's plan at the time of the choice decides; after an upgrade the extra spots go to past matches stored since. Two columns on the rule hold the choice: `past_until` (an event over by then is past) and `past_picks` (the chosen event ids). `name_rule_may_take` lets the rule take a chosen event, or one that ended after `past_until`. Until the choice is made both are null, and every event that is over counts as past. A match that is not chosen stays in the event picker.
  - **When it chooses.** At the end of a scan, after every rule has run (`pick_past_matches`), so an event another rule took uses no spot. "Newest" is by start, also in an oldest-first diary. If the calendar could not be read, it chooses only when there is a stored match. A name saved while the calendar is being read is left to its look-back. A rule that is off chooses none; turned on later, it drafts only what ends after that choice.
  - **A failed event** keeps its spot. The choice clears `rules_evaluated_at` on the chosen events, so any later sweep makes a draft that a failure or a crash left out. No other event takes its place.
  - **Free spots.** When fewer were chosen than the plan allows, the end of each scan gives the free spots to past matches stored since, newest first. After 30 days nothing qualifies. A deleted draft frees no spot.
  - **A choice starts again** when the word changes on a rule that is on, and when the diary is handed over. New capitals are not a new word, because matching ignores them. The first choice for a word counts the matches this rule drafted before, those in the trash too, so going back to an earlier name (a typo put right) adds only what is missing from the newest 5.
  - **Locks.** Evaluation, the choice and the hand-over lock the rule before the diary's row and before any event (evaluation with a shared lock), so a choice can't change under an evaluation.
  - **Not covered.** With `recurring: per_series` on the name rule itself, 5 events of one series make 1 draft. A calendar disconnected for weeks and then reconnected can still make many drafts. A diary restored from the trash whose rule was never made gets up to 5 (3 on Free) at its next scan.
- **What lifts both limits** (`lift_name_limit`):
  1. "Apply to past days" on the name rule itself. Applying any other rule does not lift it, though that button runs every rule.
  2. A backfill, for the events inside its dates only.

  A scan with "Past days" does not lift it.
- **The look-back.** When a diary PATCH makes the rule, or changes the word of a rule that is on, the API queues `run_name_rule_task`. It chooses the newest 5 past matches (3 on Free) for the new word among the stored events and runs the rules on them. With no match stored it chooses nothing, and the next scan does. While a scan or backfill holds the diary it waits (`ScanRunning`). Entries the old name made stay. Creating or restoring a diary queues no look-back; its next scan chooses.
- **Retries.** If the look-back fails on an event, or a scan is running, the task is tried again up to 3 times (4 tries in all). After that the task fails, Celery logs it, and the next scan finishes the work. Logs hold the event id and the error type only.
- **The backfill's look-back.** For each week chunk, after the sweep (`sweep_due_events`, which lifts the limit for events in the dates that were never evaluated), the backfill runs the name rule alone over events in the chunk that were already evaluated and have no entry. Rules the owner wrote are not run again. An event the sweep or the name rule fails on counts in the run's "couldn't be saved or checked" note when it is in the backfill's dates. It counts once, however many weeks it fails in, and still counts if a later week makes its entry. An event outside the dates is not counted; the next scan tries it again.
- **In the dates** means the event overlaps them: `occurred_at < end` and (`ends_at > start` or `occurred_at >= start`). An event that only touches the start (it ends exactly at `start`) is out. An event with no start is in when its end is after `start` and not after `end`. Days are UTC.
- **Order.** Events are handled newest first (by start), so on Free the month's 5 AI drafts go to roughly the newest events. This holds for the events a scan hands to ingestion, the sweep (`sweep_due_events`) and the look-back. The exception: in a diary with an enabled rule that has `recurring: per_series`, they go oldest first, because a series entry takes its date from the first event handled (`oldest_first` in `workers/rules.py`).

### Copies of one happening

Built 2026-12-13 for tracker row 101. Code: `workers/twins.py`, called from `workers/rules.py`, `workers/name_picks.py`, `workers/llm.py`, `routers/v1/calendar_events.py` and `routers/v1/entries.py`.

**Why.** One happening often reaches the calendar more than once: both parents type "Swim class", a parent adds what the school's invite already added, Gmail adds a booking the parent also typed. Google gives each copy its own event id, events are stored by that id, and rules make one entry per event, so each copy made its own draft. The parent then had to find and delete the extras. That is a chore the app made, against goal point 1 (`design/00-vision.md`: almost no effort), and the family reading two entries about one swim class is point 2 done badly.

**What counts as a copy ("twin").** Two `google_calendar` events of one diary that start at the same moment (`occurred_at`) and either:
- carry the same `iCalUID` (Google's id for one meeting in every calendar it is in, stored in the payload since this change; events stored before have none until Google sends them again), or
- have the same title as rules compare it (`fold`: capitals, spacing and apostrophes don't count). An empty title matches nothing.

The end may differ: the copy a parent typed often ends at another time than the invite. The same iCalUID at another start is another instance of a recurring event, not a copy. Not caught, on purpose: copies at different starts ("4:00" and "4:05") and copies with different titles and no shared iCalUID ("Swim" and "Emma swim class"). Loosening either would merge two different things that happen at once (two children's activities at 4 PM), which is worse than a duplicate, because a merged entry loses a happening silently and a duplicate is visible.

**What follows.**

| Where | What happens |
|---|---|
| Rules (`evaluate_event_against_rules`) | A copy of an event that is on a live entry joins that entry, whatever the rules say, and queues no draft. An event that gets an entry takes along its copies that have none and are over (one checked earlier that no rule matched). When a copy joins, the entry's place is looked up again: this copy may be the one with the address. A copy of one whose entry is in the trash makes no entry: the parent already threw that happening out. It stays in the picker. The same once that entry has been erased from the trash (after 30 days): its events, their copies and a series' one entry are recognised by fingerprint (`services/erasing.py`). |
| Picker list | One row per happening; none for a happening already on a live entry. |
| Picking (`POST .../entries/from-event`) | The new entry takes the picked event's unattached copies that are over too, and still asks "Always add ...?" (`always_rule.py` counts them as one event). Picking a copy of a happening already on a live entry attaches it there and returns that entry (201, no draft). |
| Drafting, fallback body, entry page | Each happening counted once (`collapse`). The copy with the most details stands for the others: one with a title (a private event in someone else's calendar has none), then a place, then more guests, then a longer description. |
| Name rule's past picks (`pick_past_matches`) | A copy of a chosen event goes with it and takes no spot, then or at a later choice (`_free_spots` counts happenings). An unattached match whose copy is on an entry, live or in the trash, takes none. Copies on separate drafts the rule made take one between them. |
| End of each scan (`merge_twin_drafts`) | Duplicate drafts made before this change are merged (below). |

**Merging duplicates already made.** At the end of each scan, after the rules and the name rule. A draft is merged when it is an untouched AI draft (`is_untouched_auto_draft`: a rule or a calendar pick made it, nobody edited its text, not published) whose place, time zone and date no parent set (who set a date isn't stored, so any date its events don't give counts as a parent's), has no photo and no Google Photos pick in progress, and every one of its events has a copy on one other live entry. Its events move to that entry, its rule matches and series claims follow, and it goes to the trash, where the parent can restore it. The entry it joins is an entry a person touched, or else the better of two untouched drafts: one the AI wrote over the plain fallback list, then the older. Its place is looked up again. It never touches what a person put in, the same line as cancellations above. Just before the move both entries are locked and everything is checked again (`_lock_and_recheck`): an edit, a photo or another event added meanwhile keeps the draft, and so does the other entry being deleted or losing its copy. The next scan looks again. Each draft is committed on its own. A save that was already waiting when its draft went to the trash (edit, publish, add a photo) gets a 404 (`lock_live_entry`) instead of landing in the trash. A merged draft is not counted in the scan's `entries_created`. A failed merge is logged (`merge_twin_drafts_failed`, error type only) and tried again at the next scan; it is not shown as a scan error. The AI draft it already spent is not given back.

**Locks.** Evaluation and picking take a transaction-scoped advisory lock on (diary, start) after the name rule and before the event row, so two copies evaluated at once can't each make an entry. The merge locks the draft's events, then both entries in id order: events before entries, as a cancellation does.

**Cancelling or moving one copy.** As for any entry with several events: an untouched draft keeps the other copy and is redrafted (free). Nothing new.

## Idempotency

1. `events.external_id` UNIQUE prevents duplicate calendar event ingestion. Copies of one happening with different ids are a separate matter: [Copies of one happening](#copies-of-one-happening).
2. `photos.external_id` UNIQUE prevents duplicate photo ingestion.
3. Per-task `task_key` Redis marker (24h TTL) protects against Celery retries re-running completed work.

## Backoff and rate limits

```
on Google API 429:
  if Retry-After header present: wait that long
  else: wait 2 ** attempt seconds (1, 4, 16 max)
  retry up to 3 times within the same task

if all retries exhausted with 429:
  scan_jobs.consecutive_failures += 1
  scan_jobs.next_scan_after = now() + min(60 * 2 ** consecutive_failures, 24h)
  log scan_run status = 'partial' (other source may have succeeded)

on success:
  scan_jobs.consecutive_failures = 0
  scan_jobs.next_scan_after = now() + scan_interval_minutes
```

Backoff is **per-diary**, not per-user.

## Backfill mode

`POST /v1/diaries/{id}/scan/backfill` body `{from_date, to_date, sources}`. Worker chunks by week to spread quota. Chunks do not overlap.

```
backfill_diary(diary_id, from_date, to_date, sources):
  for each week chunk in [from_date, to_date]:
    if backfill_runs.status == 'cancelled': break
    if 'calendar' in sources: ingest the chunk's events in-process
    if 'photos' in sources:   scan_photos_chunk(...)
    sweep_due_events(...)      # in-process; no Celery hop
    sleep(2s)
```

- There is no per-chunk weather step. Drafting adds weather.
- `entries_created` counts only entries created during the run.
- If the scan lock is held, the backfill waits and retries (60 s, 5 times), then fails with "Another scan was still running. Try the backfill again in a few minutes."
- An event that cannot be saved, or an event in the backfill's dates that the rules cannot be run on, is skipped and counted. The run still completes, and its note says "N events couldn't be saved or checked. Run the backfill again to retry them." (or "1 event couldn't be saved or checked. Run the backfill again to retry it."). The diary page shows the note on completed runs.

Hard cap: 365 days. Default cap from OAuth doc is 90 days (`photos_backfill_days_max`). Backfill takes the same `scan_lock:{diary_id}` so it can't collide with scheduled scans.

Cancellation: `DELETE /v1/diaries/{id}/scan/backfill/{runId}` sets `backfill_runs.status='cancelled'`. Worker checks at each **weekly chunk boundary** and exits cleanly — it does not abort mid-week or roll back a partially-completed week. Already-ingested events stay (idempotent re-runs are safe). If a week was already started when cancellation arrives, that week completes before the worker stops.

## Concurrency

Redis lock `scan_lock:{diary_id}` with 10-min TTL. Beat skips diaries that are locked. Manual `/scan/run`, scheduled scans, and backfill all serialize on this lock per diary.

## Quiet hours and notifications

Scans run on schedule regardless of quiet hours — data freshness matters. Only the *notification* is delayed: when a draft is generated during a user's quiet hours window, the notification dispatch task gets `eta=quiet_hours_end` so it fires at the start of the next active window. Default quiet hours: **20:00 → 07:00** in user's timezone.

## Photo handling edge cases

- Photos with no GPS still ingest and attach via timestamp-only matching.
- The metadata-first filter keeps screenshots/selfies out via "rear camera OR has location" check. **This filter applies to Google Photos auto-ingest only.** User-uploaded photos (via `POST /v1/photos/upload-url` → `POST /v1/photos/{id}/finalize`) bypass the filter entirely — the user has explicitly chosen to upload them.
- Photo-only entries (no calendar event) are still **drafts** requiring user review. No exception to the "always drafts first" rule; § Entries that share themselves covers only entries a rule made.
- Open-Meteo weather enrichment (per `enrichments` table): before fetching weather for an `entry_date`, the worker checks `enrichments` for an existing row with `kind='weather'` and `entry_id` matching the entry. If found, skip the Open-Meteo API call. This prevents redundant fetches during backfill and retries.

## Entries that share themselves

Row 169. The design and the reasons: `docs/superpowers/specs/2027-01-01-self-sharing-entries-design.md`.

- **The setting is the rule's** (`options.sharing`): `draft` (kept, no notices), `ask` (the default) or `auto`. When several rules made one entry, the most careful counts; a rule that is off counts as `ask`. A new owner never chose `auto`: a handover turns it into `ask`.
- **One function decides:** `self_share.states` says whether a draft is going out, or why it waits. The task and the pages use it. The bell reads the clock itself, so for up to 5 minutes after something changed it can still say that a draft will be shared.
- **The clock** (`entry_self_shares`) runs 24 hours from when everything is right, for the draft as its `review_version` and its events say it was. `share_entries` looks every 5 minutes, holding the entry's row and its rules' rows: it starts a clock, starts it again after any change, clears it when something holds the entry back, and publishes through `finish_draft`, the code behind the Publish button, with no publisher. Never early, up to about 10 minutes late. More than an hour late (the server was off, or an older release ran) it isn't shared but gets a new 24 hours, because nobody could see the banner or stop it. Publishing and restoring from the trash end the clock.
- **The email:** the same task then queues one for each owner and editor whose entries' clocks have run undisturbed for 15 minutes ([07-notifications.md](07-notifications.md) § Email).
- **For good:** "Keep as draft", unpublishing, and a restore from a backup, which stops every draft a rule had made, because a "Keep as draft" pressed since that night is lost with it. The restore also turns every `auto` rule to `ask`, because one may have been turned off since.
- **Private events** hold an entry back, also when only a copy in another parent's calendar is private (`twins.held_back_copies`).
- **A photo from before anybody else was in the diary** starts nothing (`before_people`): months of drafts must not all go out the day after the first person joins. Another photo does.
- **Only entries made after the rule became `auto`.** Turning it off and on starts that time afresh.
- **Photos added without a person (row 150) must not start the clock** without a new decision by Andrew: adding the photo is the parent's OK.

## Failure modes

| Failure | Behavior |
|---|---|
| Google API 5xx | Backoff retry. After 3 failures, scan_run status='partial' or 'failed', `consecutive_failures++`. Next scan delayed exponentially. |
| LLM generation fails for one Entry | Logged in `llm_generations`. Entry stays draft empty-body. Notification fires. Other entries unaffected. |
| Worker crash mid-scan | Celery retries (max 3). Redis lock 30-min TTL self-releases. Idempotency prevents duplicate ingestion. |
| Token refresh fails | `ensure_fresh_access_token` takes a per-`(user_id, provider)` Redis advisory lock (`oauth_refresh:{user_id}:{provider}`, 30-second TTL). The second concurrent worker waits, then re-reads `oauth_tokens` and uses the freshly-stored access token. Without this lock, Google rotates the refresh token on the first call; the second call gets `invalid_grant` and mistakenly marks the integration revoked. If the refresh call itself fails (token expired or revoked at Google), `oauth_tokens.revoked_at` is set, the source is skipped, and a "reconnect Google" notification fires. |
| Photo store (Garage) unreachable for upload | `photos.finalized_at IS NULL`; orphan sweeper cleans after 24h. |
| User hit tier limit during auto-generation | Events still ingest. `generate_entry_draft` returns early without an LLM call and records an `llm_generations` row with `error='ai_draft_limit'`. An entry with no text, or with machine-only text a background redraft would have replaced, gets the plain event list (`body_source='fallback'`); a person's own text is left alone. The entry page shows the "Out of AI drafts" note: write it yourself, or generate it when the month resets. |

## Observability

- `scan_runs` table holds per-run audit. Read via `GET /v1/diaries/{id}/scan/runs`.
- Fleet view via `GET /v1/admin/scan-jobs`.
- Structured logs (`structlog`) with `diary_id`, `scan_run_id`, `task_id` on every log line.

## Time and timezones

Full rules are in [`design/time-and-tz.md`](time-and-tz.md). Summary for worker code:

- All date assignment uses `(now() AT TIME ZONE diary.timezone)::date` — never bare `now()::date`.
- Google Calendar events arrive in UTC; convert both `start` and `end` to the diary's timezone before assigning `entry_date` and `entry_end_date`.
- Floating-time events (no TZ in the iCal data) are treated as if they were in the diary's timezone.
- DST: a single-day event spanning 23h or 25h still counts as one day. No special casing.
- Event grouping, backfill chunking, and `dispatch_due_scans` use UTC internally; only the date-assignment step requires diary-timezone conversion.

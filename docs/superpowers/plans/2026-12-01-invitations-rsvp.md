# Invitations and RSVP (piece 2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A parent makes an invitation in a diary and publishes it. Family who can see the diary find it under "Coming up" and RSVP signed in. Anyone given its link opens it without signing in, sees the details, the count of who's coming and the attached wish list, and RSVPs with a name; afterwards they get a private link to change or delete their answer. The parent sees every answer and can cancel the party.

**Architecture:**
- **Reuses piece 1's foundation unchanged in shape:**
  - `public_links` gains the kind `'party'`;
  - `/v1/public/{token}` answers for either kind;
  - the same limiter, headers, log redaction and `/p/[token]` page.
- **New tables:** `parties` and `party_rsvps`. The rules (caps, who sees what, when RSVPs close) live in `services/parties.py`, used by the signed-in router `routers/v1/parties.py` and by the public router.
- **The guest's private link** is the invitation's own link with the RSVP secret in the URL fragment: `/p/{token}#rsvp={secret}`. Browsers never send a fragment to a server, so the secret cannot reach Cloudflare's, the FortiGate's, Caddy's or the API's logs. The page reads it in the browser and sends it in an `X-Rsvp-Secret` header.
- **An attached wish list** is shown inside the invitation page. Its claims go through the invitation's token, to the same claim routes piece 1 built.
- **A nightly worker job** deletes food and allergy notes 30 days after the party.

**Tech Stack:** FastAPI, SQLAlchemy async, Alembic, Postgres 16, slowapi, Celery beat, Next.js 16.4 / React, Jest, Playwright.

**Spec:** `docs/superpowers/specs/2026-11-23-invitations-and-wish-lists-design.md` (approved by Andrew 2026-11-23), § Shared foundation and § Piece 2. Piece 1's plan, `docs/superpowers/plans/2026-11-24-wish-lists.md`, and the PR #100 body hold the rulings this builds on. The core goal: `design/00-vision.md` (point 3 and its exception).

## Calls for Andrew to check (behaviour he'll see; the spec leaves these open)

1. **End time is optional.** Start time is required. If there's an end time, it must be after the start, so no overnight parties.
2. **"12 coming"** is the adults plus children of every **Yes** answer. Maybe and No aren't counted.
3. **"RSVP by" is shown, not enforced.** Late answers are still taken.
4. **RSVPs close at the end of the party day** (the diary's date). After that the page still opens until the link expires, a week later, but it shows no RSVP form. A guest can still delete their own answer.
5. **Cancelling** shows the title, the date and "This party is cancelled". It hides the place, the note, the wish list, the count and the form.
   - The link preview reads "Cancelled: {title} · {date}".
   - "Coming up" keeps the invitation, marked "Cancelled".
   - The parent can undo a cancel.
6. **Only a published wish list can be attached.** If the list is unpublished later, the invitation stops showing it.
7. **The parent (and editors) can remove any RSVP**, for example a joke or duplicate answer.
8. **Free's 1 invitation a month** counts the invitations that exist. Deleting one, for example a mistake, frees the month's slot.
9. **A Yes answer needs at least one person.** Adults and children are 0–20 each.

## Global Constraints

**Working rules**
- Branch `feat/invitations` in the worktree `.worktrees/invitations`, never in the main checkout.
- Stage explicit paths only; never `git add -A` or `-a`. Never `ruff format` the whole tree; format only the files you touched.
- Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Before reporting DONE, run the full `make typecheck` and `make lint`, not only the focused tests (piece 1's Task 4 mypy error was caught only by `make test-all`).
- **Run new e2e specs** with `--repeat-each=5 --retries=0`.
- **In the worktree, build the web with `npm run build -- --webpack`.** Turbopack fails there because `node_modules` is a symlink.

**Names**
- Internally the new thing is a **party**: `parties`, `party_rsvps`, `/v1/diaries/{id}/parties`, `/v1/parties/{id}`. People see **Invitation**.
- "Invitations" in the code already means diary sharing (`/v1/invitations`, `services/sharing.py`). Don't touch or reuse it.

**Links and lifetime** (piece 1's rules, applied to parties)
- **Links:** `create_link(db, diary_id=…, kind="party", target_id=party.id)`; widen `LinkKind` to `Literal["wish_list", "party"]` and the `ck_public_links_kind` CHECK to `kind IN ('wish_list','party')`.
- **Lifetime:** a party link opens its page only while all of these hold:
  - `resolve_link` passes (not revoked, diary not deleted, owner active);
  - the party is `published`;
  - `link_expired(party_date, diary.timezone)` is false.
- **Dead links:** every dead state gives HTTP 404 `"link_inactive"`, as in piece 1.
- **Cancelled parties:** a cancelled party is **live**; it shows the cancelled page (call 5).
- **RSVPs open** (`rsvp_open`) while: not cancelled, and the diary's local date ≤ `party_date` (call 4). Otherwise new RSVPs and changes give 409 `rsvp_closed`. Deleting your own RSVP is always allowed while the link is live.

**What the public page shows**
- **Shown:**
  - title, `party_date`, `start_time`, `end_time`, `place`, `note`, `rsvp_by`, `no_gifts`;
  - `cancelled`, `rsvp_open`;
  - `shared_by` (the owner's display name, through `shared_by_name`);
  - `coming` (call 2);
  - the attached wish list in piece 1's public shape, or null.
- **When cancelled:** `place`, `note`, `wish_list` and `coming` are null.
- **Never shown:**
  - the diary's name, `subject_name`, entries, photos or places;
  - any other guest's name, answer or note;
  - an email address as a name.

**The guest's private link**
- The RSVP secret is `secrets.token_urlsafe(24)`, stored as `hash_token(secret)` in `party_rsvps.secret_hash` (unique). It is returned once, at creation.
- The private link is `/p/{token}#rsvp={secret}`. The secret never appears in a path, a query string or a log line.
- The browser remembers it in localStorage under `pd-rsvps`, keyed by the party token, as `{ [token]: secret }`.
- A secret works only with its own party's token. A secret for another party gives 404 `rsvp_not_found`.

**Methods on `/v1/public/`**
- Use only `GET`, `POST` and `DELETE`, the three methods Andrew's edge review covers. Change an RSVP with `POST /v1/public/{token}/rsvp`, not `PUT` or `PATCH`.

**Rate limits and caps**
- **Per-IP limits:** the existing `PUBLIC_READ_LIMIT` (60/minute) on `GET`s, `PUBLIC_WRITE_LIMIT` (20/hour) on RSVP create, change and delete. All are on `public_limiter` (`key_style="endpoint"`).
- **Caps:**
  - 100 RSVPs per party (`MAX_RSVPS = 100`; signed-in RSVPs count too): 409 `party_full`;
  - name 1–60 characters after trimming;
  - adults and children 0–20 each; a Yes needs adults + children ≥ 1 (422 `invalid_rsvp`);
  - food note up to 500 characters.
- **My calls:**
  - title 1–120;
  - place up to 300;
  - note up to 500;
  - `end_time > start_time` when given (422 `invalid_times`).

**Plan limit**
- New `LimitSource` `"party"` and `PlanLimits.parties_per_month`: Free 1, Plus `None`, Family `None`.
- **What counts:** parties existing in diaries the owner owns, created in the current `usage_period` month (`services/ai_drafts.usage_period`, the owner's timezone). This is call 8.
- **When it's checked:** on create only, against the diary owner's tier, whoever creates it. Lock the owner's `users` row `FOR UPDATE` before counting, so two creates can't both take the last slot.
- **Refusal:** `tier_limit_error(source="party", limit=1, current=n, needed=n + 1, resets_on=period.resets_on)`.

**Roles**
- **Managers** (owner or editor; `role` None or `"editor"` from `_get_diary_or_404`):
  - create, edit, publish, unpublish, cancel, undo a cancel, delete;
  - turn a link off and make a new one;
  - see every RSVP with name and food note;
  - remove any RSVP.
- **Viewers:** see published parties only, and RSVP signed in.
- **The owner's display name:** publishing needs it, exactly as wish lists do (409 `display_name_required` with `caller_is_owner`).

**Read-only diaries** (`services/read_only.py`)
- **Blocked** (`ensure_diary_writable`): create, edit, publish, undo a cancel, new link.
- **Allowed:**
  - viewing;
  - RSVPs, signed in and public;
  - deleting RSVPs;
  - cancel, unpublish, link off, delete.
- **Existing links** keep working.

**"Coming up"**
- `GET /v1/diaries/{id}/coming-up` gains `parties`: published parties with today ≤ `party_date` ≤ today + 42 (`COMING_UP_DAYS`), in the diary's timezone, cancelled ones included and marked.
- Both lists are shown together on the web, soonest first.

**Food notes**
- **Deletion:** set to NULL once the diary's local date > `party_date + 30` (`FOOD_NOTE_DAYS = 30`), by a daily Celery beat job.
- **What stays:** names and headcounts stay until the parent deletes the invitation.

**Copy fixed by the spec or these calls**
- Page and form copy:
  - "You're invited"
  - "Yes" / "No" / "Maybe"
  - "This party is cancelled"
  - "No gifts, please"
  - "{n} coming" ("1 coming" for 1; nothing when 0)
  - "This link is no longer active"
- Link preview titles:
  - `You're invited: {title} · {EEE d MMM}`
  - `Cancelled: {title} · {EEE d MMM}`
- Every `party_date` and `rsvp_by` on screen goes through `formatListDate`.
- **Plan-limit note:** `Free plan: 1 invitation a month. You can make another on {formatResetDate(resets_on)}.`
- **The guest's link line:** "Keep this link to change or delete your answer:", followed by a Copy button.

**Before the PR**
- Run `make test-all`, then the dev-stack check: `make up`, `make migrate`, `make down`, `make up`, `make test-smoke`, `make down`. Never run them at the same time.

**Before the deploy**
- **Edge review:** the edge review from piece 1 covers these paths and methods. Task 7 adds only the new request shapes to its checklist.
- **Pre-deploy dump:** this piece has a migration, so take a pre-deploy dump first.
- **Andrew's OK:** the deploy needs his explicit OK.

## Review Focus

1. **Two guests take the 100th RSVP at the same moment.**
   - Exactly one wins; the other gets 409 `party_full`.
   - Tested in Task 2 with two concurrent sessions: lock the party row `FOR UPDATE` before counting.
2. **The timezone edge of RSVP closing, food-note deletion and expiry.**
   - Use a diary in `Pacific/Auckland` at the server's UTC evening.
   - RSVPs are open on `party_date` local and closed on `+1`.
   - The note survives on `+30` and is gone on `+31`.
   - The link works on `+7` and is dead on `+8`.
   - Tested in Tasks 2 and 3 with `now=`.
3. **The RSVP secret leaking.**
   - A secret must never be accepted in the path or the query string.
   - A secret from party A on party B's token gives 404.
   - The manager view never returns `secret_hash`.
   - Tested in Task 3. A Jest test in Task 5 checks the fragment is read and then cleared from the address bar with `history.replaceState`, so a screenshot or a shared tab doesn't carry it.
4. **A claim on an attached wish list through the party token after the list was unpublished, or after the party was cancelled.**
   - Each gives 404 `link_inactive`, never a claim.
   - Tested in Task 3.
5. **Free's monthly count at the month edge.**
   - Use an owner in `America/Los_Angeles` creating on 30 Nov 23:30 local (1 Dec UTC).
   - It counts in November; a second one on 1 Dec 00:30 local is allowed.
   - Tested in Task 1 with `now=`.

---

### Task 0: Branch setup

- [ ] **Step 1:** `git worktree add .worktrees/invitations -b feat/invitations origin/main`. Confirm that `docs/superpowers/plans/2026-12-01-invitations-rsvp.md` is present (commit it first if Andrew approved the plan on main).
- [ ] **Step 2:** Symlink main's `apps/web/node_modules`, `apps/api/.venv` and `apps/api/.env` into the worktree. Remove them again before `git worktree remove`.

---

### Task 1: Parties: schema, plan limit and the owner's endpoints

**Files:**
- Modify: `apps/api/app/models/__init__.py` (`Party`, `PartyRsvp`; `PublicLink` kind check; `Diary.parties` relationship)
- Create: `apps/api/alembic/versions/0024_parties.py`
- Modify: `apps/api/app/services/public_links.py` (`LinkKind`; move the display-name check here)
- Modify: `apps/api/app/routers/v1/wish_lists.py` (call the moved check)
- Modify: `apps/api/app/services/tier.py` (`"party"`, `parties_per_month`)
- Create: `apps/api/app/services/parties.py`
- Create: `apps/api/app/routers/v1/parties.py`; register it in `main.py`
- Modify: `apps/api/app/workers/hard_delete.py`
- Test:
  - `apps/api/tests/integration/test_parties.py`
  - `test_migration_0024.py`
  - `tests/integration/party_helpers.py`
  - new cases in `test_hard_delete.py`, `test_handover.py`, `tests/unit/test_plans.py`

**Interfaces:**
- **`Party`** (`parties`):
  - `id`; `diary_id` FK CASCADE;
  - `title` String(120);
  - `party_date` Date;
  - `start_time` Time;
  - `end_time` Time null;
  - `place` String(300) null;
  - `note` String(500) null;
  - `rsvp_by` Date null;
  - `wish_list_id` FK wish_lists SET NULL, null;
  - `no_gifts` Boolean default false;
  - `status` String(10), check `IN ('draft','published')`, default `'draft'`;
  - `published_at` null;
  - `cancelled_at` null;
  - `created_by_user_id` FK users SET NULL;
  - timestamps.
  - Checks:
    - `NOT (no_gifts AND wish_list_id IS NOT NULL)`;
    - `end_time IS NULL OR end_time > start_time`.
- **`PartyRsvp`** (`party_rsvps`):
  - `id`; `party_id` FK CASCADE;
  - `user_id` FK users **CASCADE**, null (piece 1's ruling: SET NULL plus the name check blocked account deletion);
  - `name` String(60) null;
  - `answer` String(5), check `IN ('yes','no','maybe')`;
  - `adults` SmallInteger, `children` SmallInteger, each check `BETWEEN 0 AND 20`;
  - `food_note` String(500) null;
  - `secret_hash` Text null, unique;
  - timestamps.
  - Checks and indexes:
    - check `user_id IS NOT NULL OR name IS NOT NULL`;
    - partial unique `(party_id, user_id) WHERE user_id IS NOT NULL`;
    - index `(party_id)`.
- **The migration** widens `ck_public_links_kind` (drop and re-create) and downgrades cleanly. The downgrade deletes `kind='party'` link rows first.
- **`services/public_links.py`:**
  - `LinkKind = Literal["wish_list", "party"]`;
  - `async def ensure_owner_display_name(db, diary: Diary, *, caller_is_owner: bool) -> None`, which raises piece 1's 409 `display_name_required` unchanged. The wish-list publish calls it, and its existing tests must still pass untouched.
- **`services/tier.py`:**
  - `"party"` in `LimitSource`;
  - `parties_per_month: int | None` (free 1, plus None, family None);
  - an explicit `party` branch in `_limit_for_source` (the fallthrough today returns photos-per-entry).
- **`services/parties.py`:**
  - Constants: `MAX_RSVPS = 100`, `FOOD_NOTE_DAYS = 30`, `MAX_NAME_LENGTH = 60`.
  - Schemas:
    - `PartyCreate{title, party_date, start_time, end_time?, place?, note?, rsvp_by?, wish_list_id?, no_gifts=False}`;
    - `PartyPatch`, the same fields, all optional.
    - Both use piece 1's `Title` / `Note` annotated types where they fit.
  - `async def ensure_party_allowed(db, diary: Diary, now: datetime | None = None) -> None` is the monthly limit (Global Constraints).
  - `async def load_party(db, party_id, *, lock: bool = False) -> Party` returns 404 `not_found`.
  - `async def check_attachable(db, party: Party, wish_list_id: UUID | None) -> None`: the list must be in the same diary (else 422 `wish_list_not_in_diary`) and published (else 409 `wish_list_not_published`). Setting `wish_list_id` clears `no_gifts`, and the reverse.
  - Output schemas:
    - `PartyOut`: `id, diary_id, title, party_date, start_time, end_time, place, note, rsvp_by, no_gifts, status, cancelled: bool, rsvp_open: bool, coming: int, wish_list: {id, title} | None, my_rsvp: RsvpOut | None, rsvps: list[RsvpOut] | None, link: LinkOut | None, shared_by: str | None`.
    - `rsvps`, `link` and `shared_by` go to managers only. `wish_list` goes to viewers only if the list is published.
  - `RsvpOut`: `{id, name, signed_in, answer, adults, children, food_note, updated_at}`. `name` is `person_name(user)` for a signed-in RSVP, else the typed name.
  - `PartySummaryOut`: `{id, diary_id, title, party_date, start_time, status, cancelled}`.
  - Helpers: `def coming_count(party) -> int` and `def rsvp_open(party, diary_tz, now=None) -> bool`.
- **Endpoints**, each using `_get_diary_or_404` for the role. Every manager write calls `ensure_diary_writable` except those allowed on read-only (Global Constraints).
  - `POST /v1/diaries/{diary_id}/parties` (manager): `ensure_party_allowed`, then 201 `PartyOut`.
  - `GET /v1/diaries/{diary_id}/parties` (any member): `list[PartySummaryOut]` by `party_date`; viewers get published only.
  - `GET /v1/parties/{id}`: a viewer asking for a draft gets 404.
  - `PATCH /v1/parties/{id}` and `DELETE /v1/parties/{id}` (manager). Delete also revokes the links and deletes the link rows.
  - Publishing:
    - `POST /v1/parties/{id}/publish` follows the same rules as the wish-list publish: a no-op if already published, and it needs the owner's display name.
    - `POST /v1/parties/{id}/unpublish`.
  - Cancelling:
    - `POST /v1/parties/{id}/cancel`: sets `cancelled_at`; allowed on read-only.
    - `POST /v1/parties/{id}/uncancel`: writable.
  - Links:
    - `POST /v1/parties/{id}/link/off`;
    - `POST /v1/parties/{id}/link/new`, which gives 409 `party_not_published` on a draft.

- [ ] **Step 1: Write the failing tests** in `test_parties.py`, using `party_helpers` (`_new_party`, `_token_of`, mirroring `wish_list_helpers`) and `sharing_helpers` for a viewer and an editor:
  - `test_owner_creates_party_viewer_sees_published_only`
  - `test_viewer_cannot_create_edit_publish_cancel` (403 or 404 on each manager endpoint)
  - `test_end_time_must_follow_start` (422 `invalid_times`; `end_time` None is accepted)
  - `test_attach_wish_list_rules`, covering:
    - another diary's list gives 422;
    - a draft list gives 409 `wish_list_not_published`;
    - attaching clears `no_gifts`, and setting `no_gifts` clears the list;
    - deleting the list sets `wish_list_id` to null.
  - `test_publish_needs_owner_display_name` (same expectations as piece 1's test)
  - `test_publish_gives_link_new_link_kills_old`
  - `test_unpublish_then_publish_gives_fresh_token`
  - `test_cancel_and_uncancel`, covering:
    - cancel works on a read-only diary;
    - uncancel gives 403 `tier_limit` with `details.source == "diary_read_only"` there.
  - `test_read_only_diary_blocks_create_edit_publish`
  - `test_free_one_party_a_month`, covering:
    - the second create gives 403 with `details.source == "party"`, `limit == 1` and `resets_on`;
    - Plus is unlimited;
    - deleting the first frees the slot (call 8);
    - an editor creating on a Free owner's diary counts against the owner.
  - `test_free_month_edge_uses_owner_timezone` (Review Focus 5)
- In `tests/unit/test_plans.py`:
  - `test_required_tier_party` (`required_tier("party", 2) == "plus"`).
- In `test_hard_delete.py`:
  - `test_hard_delete_removes_parties_rsvps_and_links`.
- In `test_handover.py`:
  - `test_handover_keeps_parties` (the party stays in the diary and its link still resolves).
- In `test_migration_0024.py`:
  - upgrade, insert a `kind='party'` link, downgrade, upgrade.

- [ ] **Step 2:** Run `.venv/bin/pytest tests/integration/test_parties.py tests/integration/test_migration_0024.py tests/integration/test_hard_delete.py tests/integration/test_handover.py tests/unit/test_plans.py -v`. Expected: FAIL.

- [ ] **Step 3: Implement** the models, the migration, the tier changes, `services/parties.py`, the router, the moved display-name check and the hard-delete lines. In `hard_delete.py`, delete `PartyRsvp`, then `Party`, before the wish-list deletes, since `parties.wish_list_id` points at `wish_lists`.

- [ ] **Step 4:** Run the same command, then `.venv/bin/pytest tests/integration/test_wish_lists.py -q`. Expected: PASS, with piece 1 unchanged.

- [ ] **Step 5:** Commit with the message `feat(api): invitations: drafts, publish, cancel, links and the Free monthly limit`.

---

### Task 2: RSVPs in the app, the parent's view, "Coming up" and the food-note job

**Files:**
- Modify: `apps/api/app/services/parties.py`, `apps/api/app/routers/v1/parties.py`
- Modify: `apps/api/app/routers/v1/wish_lists.py` (`get_coming_up`)
- Modify: `apps/api/app/workers/beat_tasks.py`, `apps/api/app/workers/celery_app.py`
- Test:
  - `apps/api/tests/integration/test_party_rsvps.py`
  - `apps/api/tests/integration/test_food_note_sweep.py`

**Interfaces:**
- **`RsvpIn`:**
  - `{answer: Literal["yes","no","maybe"], adults: int = 0, children: int = 0, food_note: str | None, name: str | None}`;
  - validates the caps and the Yes rule (422 `invalid_rsvp`);
  - `name` is required (1–60 after trimming, else 422 `invalid_name`) only on the public path.
- **`async def upsert_rsvp(db, party: Party, diary: Diary, body: RsvpIn, *, user: User | None = None, secret: str | None = None, now=None) -> tuple[PartyRsvp, str | None]`:**
  - locks the party row `FOR UPDATE`;
  - gives 409 `rsvp_closed` unless `rsvp_open`;
  - gives 409 `party_full` when creating the 101st.
  - With `user`, it finds or creates that user's RSVP and ignores `name`.
  - Without `user` or `secret`, it creates a guest RSVP and returns `(rsvp, new_secret)`.
  - With `secret`, it updates the matching RSVP of this party, else 404 `rsvp_not_found`.
- **`async def delete_rsvp(db, party: Party, *, user=None, secret=None, rsvp_id=None) -> None`:**
  - `rsvp_id` is the manager path; the router checks the role.
  - Otherwise it deletes the caller's own RSVP, or gives 404 `rsvp_not_found`.
- **Signed-in endpoints:**
  - `POST /v1/parties/{id}/rsvp` (any member; published parties only) takes `RsvpIn` and returns `PartyOut`.
  - `DELETE /v1/parties/{id}/rsvp` (own).
  - `DELETE /v1/party-rsvps/{rsvp_id}` (manager; allowed on read-only).
- **Coming up:** `GET /v1/diaries/{id}/coming-up` returns `{"wish_lists": [...], "parties": list[PartySummaryOut]}`, through `async def coming_up_parties(db, diary, now=None) -> list[Party]` in `services/parties.py`.
- **The food-note job:**
  - `async def clear_old_food_notes(db, now: datetime | None = None) -> int` sets `food_note = NULL` where the diary's local date > `party_date + 30`, and returns the rows changed.
  - Narrow candidates in SQL with `party_date < utc_today - 29`, then check each diary's timezone in Python.
  - Celery task `app.workers.beat_tasks.clear_old_food_notes`, on `crontab(minute=30, hour=12)` daily: a clock time, not an interval, because frequent deploys restart beat.

- [ ] **Step 1: Write the failing tests** in `test_party_rsvps.py`:
  - `test_viewer_rsvps_signed_in_without_a_name` (`my_rsvp` set; the manager sees the account name)
  - `test_rsvp_again_changes_not_duplicates`
  - `test_guest_never_sees_other_answers` (a viewer's `PartyOut` has `rsvps` None and its own `my_rsvp` only)
  - `test_manager_sees_all_with_food_notes_and_removes_one`
  - `test_coming_counts_yes_adults_plus_children` (yes 2+1, maybe 1+0, no 1+1 gives `coming == 3`)
  - `test_yes_needs_one_person_and_caps` (yes 0+0 gives 422; 21 adults gives 422; a 501-character note gives 422)
  - `test_rsvp_closed_after_party_day_and_when_cancelled`:
    - Auckland diary;
    - `now` on `party_date` local is open;
    - `+1` gives 409 `rsvp_closed`;
    - the caller's own delete still works.
  - `test_rsvp_cap_100_concurrent` (99 rows seeded, two sessions race, exactly one 201-equivalent and one 409 `party_full`)
  - `test_rsvp_allowed_on_read_only_diary`
  - `test_coming_up_lists_parties_and_marks_cancelled`, covering:
    - a draft is excluded;
    - +43 days is excluded;
    - a cancelled party is included with `cancelled: true`;
    - the existing wish-list cases still pass.
  - `test_account_deletion_removes_signed_in_rsvps` (CASCADE)
- In `test_food_note_sweep.py`:
  - `test_note_kept_on_day_30_gone_on_day_31` (Auckland; the name and counts stay)
  - `test_sweep_is_idempotent`

- [ ] **Step 2:** Run `.venv/bin/pytest tests/integration/test_party_rsvps.py tests/integration/test_food_note_sweep.py -v`. Expected: FAIL.

- [ ] **Step 3: Implement** `RsvpIn`, `upsert_rsvp`, `delete_rsvp`, the endpoints, `coming_up_parties`, the job and its beat entry.

- [ ] **Step 4:** Run the same command, plus `tests/integration/test_wish_list_claims.py` for the coming-up change. Expected: PASS.

- [ ] **Step 5:** Commit with the message `feat(api): RSVPs, the parent's answers, Coming up parties, food notes deleted after 30 days`.

---

### Task 3: The public API for invitations

**Files:**
- Modify: `apps/api/app/routers/v1/public.py`
- Test:
  - `apps/api/tests/integration/test_public_party.py`
  - new cases in `test_public_rate_limit.py`

**Interfaces:**
- **`PublicPageOut`** becomes a discriminated union on `kind`:
  - `{kind: "wish_list", wish_list: PublicWishListOut}` (unchanged);
  - `{kind: "party", party: PublicPartyOut}`.
- **`PublicPartyOut`:** `{title, party_date, start_time, end_time, place, note, rsvp_by, no_gifts, cancelled, rsvp_open, shared_by, coming: int | None, wish_list: PublicWishListOut | None}`. The cancelled rules are in Global Constraints.
- **`async def _live_party(db, token) -> tuple[Party, Diary]`:** 404 `link_inactive` for every dead state.
- **`_live_list(db, token)`** also accepts a party token. It resolves to the party's attached list only when:
  - the party is live and not cancelled;
  - the list is attached and published.
  - Otherwise it gives 404 `link_inactive`. The existing claim and undo routes then work unchanged with either kind of token.
- **New routes:**
  - `POST /v1/public/{token}/rsvps` takes `RsvpIn` with a required name and returns 201 `{rsvp_id, secret}`.
  - `GET /v1/public/{token}/rsvp`, with header `X-Rsvp-Secret`, returns the guest's own `{answer, adults, children, food_note, name}`. A missing or wrong secret gives 404 `rsvp_not_found`.
  - `POST /v1/public/{token}/rsvp` (header) changes it.
  - `DELETE /v1/public/{token}/rsvp` (header) deletes it.
  - Write limits are `PUBLIC_WRITE_LIMIT`; the `GET` uses `PUBLIC_READ_LIMIT`.

- [ ] **Step 1: Write the failing tests** in `test_public_party.py`:
  - `test_public_party_shows_only_page_fields`: the JSON keys are exactly the `PublicPartyOut` set. No diary name, `subject_name`, email or RSVP names appear anywhere in the body (search the raw text).
  - `test_public_party_dead_states`: each of these gives 404 `link_inactive`:
    - draft;
    - unpublished;
    - link off;
    - new link (old token);
    - deleted diary;
    - owner in deletion;
    - `+8` days.
  - `test_cancelled_party_page_hides_details` (cancelled true; place, note, wish_list and coming are null; `rsvp_open` false)
  - `test_guest_rsvp_create_read_change_delete` (the secret is returned once; read, change and delete work with the header)
  - `test_secret_only_works_on_its_own_party` (party A's secret on B's token gives 404 `rsvp_not_found`)
  - `test_secret_not_accepted_in_query_or_path` (`?secret=` and `/rsvp/{secret}` give 404 or 405, never the RSVP)
  - `test_public_rsvp_name_required_and_trimmed` (blank gives 422 `invalid_name`; `"  Sam's mum  "` is stored trimmed)
  - `test_claim_through_party_token` (a claim on the attached list works, and the list shows `taken`)
  - `test_claim_through_party_token_dead_when_list_unpublished_or_party_cancelled` (Review Focus 4)
  - `test_wish_list_token_still_works` (piece 1's shape is unchanged)
- In `test_public_rate_limit.py`:
  - `test_rsvp_write_limit_per_ip_per_route` (the 21st RSVP create from one IP in an hour gives 429; a different IP still gets 201).
  - Run the existing redaction assertion from piece 1 over an RSVP route too: the token count in the slowapi log stays at 0.

- [ ] **Step 2:** Run `.venv/bin/pytest tests/integration/test_public_party.py tests/integration/test_public_rate_limit.py tests/integration/test_public_wish_list.py -v`. Expected: FAIL on the new tests only.

- [ ] **Step 3: Implement** the union, `_live_party`, the widened `_live_list`, and the four routes.

- [ ] **Step 4:** Run the same command. Expected: PASS.

- [ ] **Step 5:** Commit with the message `feat(api): public invitation page, guest RSVPs by private link, claims through the invitation`.

---

### Task 4: Web: invitations inside the diary

**Files:**
- Modify: `apps/web/src/lib/api.ts` (`api.parties`, types `Party`, `PartySummary`, `Rsvp`, `RsvpIn`; `comingUp` returns `parties` too)
- Modify: `apps/web/src/lib/plan.ts` (`case 'party'` → `partyLimitNote(resetsOn)`)
- Create: `apps/web/src/lib/partyErrors.ts` (plain sentences, the same pattern as `wishListErrors.ts`)
- Rename and generalize: `apps/web/src/components/WishListLinkBox.tsx` → `PublicLinkBox.tsx`. Props become `{ link: {path} | null, sharedBy: string | null, busy, readOnly, onLinkOff, onNewLink, onError, onChangeName? }`, and the wish-list page is updated to use it.
- Modify: `apps/web/src/components/ComingUp.tsx`. It merges both lists by date, giving lines like:
  - `Invitation · {title} · {date}`, plus ` · Cancelled` when cancelled;
  - `Wish list · …`, unchanged.
- Modify: `apps/web/src/app/diaries/[diaryId]/page.tsx` (an "Invitations" button beside "Wish lists")
- Create: `apps/web/src/app/diaries/[diaryId]/invitations/page.tsx` (the list; a "New invitation" form for managers)
- Create: `apps/web/src/app/diaries/[diaryId]/invitations/[partyId]/page.tsx`:
  - **Managers:** edit form, publish/unpublish, cancel/undo, `PublicLinkBox`, the answers table (name, answer, adults, children, food note, Remove) with totals.
  - **Viewers:** the details plus a signed-in RSVP form (`RsvpForm`).
- Create: `apps/web/src/components/RsvpForm.tsx`, shared with the public page. Its props are `{ initial: RsvpIn | null, askName: boolean, busy, onSubmit(body), onDelete? }`.
- Test: `__tests__` beside each new or changed file.

**Interfaces:**
- **The page's load effect** is keyed on `user?.id`, not `user` (piece 1's flake).
- **The wish-list picker** offers only the diary's published lists, plus "No gifts, please" and "Neither".
- **Errors:**
  - `display_name_required` shows `DisplayNameForm` as on wish lists;
  - `tier_limit` shows `limitMessage`;
  - every other code goes through `partyErrors.ts`. Codes never reach the screen.

- [ ] **Step 1: Write the failing tests:**
  - `RsvpForm.test.tsx`:
    - Yes with 0 people disables Save;
    - `askName` false hides the name field;
    - the food-note field says who sees it: "Only {shared_by or 'the family'} will see this. It's deleted 30 days after the party."
  - `ComingUp.test.tsx`: a party and a list are merged by date; cancelled is marked.
  - `plan.test.ts`: `limitMessage` for `source: 'party'` gives the exact note in Global Constraints.
  - Invitation page tests:
    - a manager sees answers and totals;
    - a viewer sees no answers and gets the form;
    - a cancelled party shows "This party is cancelled" and no form.
  - `PublicLinkBox.test.tsx`: the existing `WishListLinkBox` tests are moved over and still pass.
- [ ] **Step 2:** Run `cd apps/web && npx jest src/components src/lib src/app/diaries` with `TZ=America/Los_Angeles`. Expected: FAIL on the new tests.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** Run the same command, then `make typecheck` and `make lint`. Expected: PASS.
- [ ] **Step 5:** Commit with the message `feat(web): invitations in the diary: make, publish, cancel, RSVP signed in`.

---

### Task 5: Web: the public invitation page

**Files:**
- Modify: `apps/web/src/lib/publicApi.ts` (`PublicPartyData`; `PublicPage` union)
- Modify: `apps/web/src/app/p/[token]/page.tsx`:
  - dispatch on `kind`;
  - metadata titles per Global Constraints;
  - `description: null` stays.
- Create: `apps/web/src/app/p/[token]/PublicInvitation.tsx`
- Modify: `apps/web/src/app/p/[token]/PublicWishList.tsx`:
  - add `embedded?: boolean`. When it's set, render a `<section aria-label="Wish list">` with an "Wish list" `<h2>` instead of `<main>` and the list's own title, date and `shared_by`;
  - its reload reads the list from either page shape: `page.kind === 'party' ? page.party.wish_list : page.wish_list`.
- Test:
  - `apps/web/src/app/p/[token]/__tests__/PublicInvitation.test.tsx`
  - a metadata test in `page.test.tsx`

**Interfaces:**
- **Remembering the guest:** `PublicInvitation` reads `#rsvp=` on mount, stores it in `pd-rsvps[token]`, and clears the fragment with `history.replaceState(null, '', location.pathname)`. With a remembered secret it `GET`s the guest's RSVP and shows "Your answer" with Change and Delete.
- **After a new RSVP** it shows the private link `${origin}/p/${token}#rsvp=${secret}`, with the copy line from Global Constraints and a Copy button.
- **A 404 `rsvp_not_found`** with a remembered secret (the parent removed it) forgets it and shows the empty form.
- **Wording that stays true with editors** (spec § Names): "Only {shared_by} and the people helping with this invitation see your answer." `shared_by` is never null on a published page; fall back to "the family".

- [ ] **Step 1: Write the failing tests** (`TZ=America/Los_Angeles`):
  - `shows details, count and the attached list`;
  - `no gifts shows "No gifts, please"`;
  - `cancelled shows only title, date and "This party is cancelled"`;
  - `reads #rsvp, remembers it, clears the address bar`;
  - `after RSVP shows the private link with Copy`;
  - `forgets a secret the parent removed`;
  - `rsvp closed hides the form but keeps Delete`.
  - Metadata cases:
    - `party preview title is "You're invited: Emma's party · Sat 14 Mar"`;
    - `cancelled preview title starts "Cancelled: "`;
    - `no description in either`.
- [ ] **Step 2:** Run `cd apps/web && TZ=America/Los_Angeles npx jest src/app/p`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** Run the same command, then `make typecheck`, `make lint` and `npm run build -- --webpack`. Expected: PASS.
- [ ] **Step 5:** Commit with the message `feat(web): public invitation page with guest RSVP and the private link`.

---

### Task 6: End to end: the phone check, automated

**Files:**
- Create: `apps/web/e2e/invitations.spec.ts`

- [ ] **Step 1:** Write `test('publish, RSVP by link, change it, RSVP signed in, cancel', …)` following spec § "How we'll know it works" item 2:
  1. The owner makes a published wish list, then an invitation dated within 6 weeks with that list attached, and publishes it.
  2. In a new context with no sign-in, open `/p/{token}`. Check that:
     - the meta `og:title` starts "You're invited: ";
     - the details and the list show.
  3. RSVP Yes, 1 adult and 2 children, with an allergy note. Check:
     - "3 coming";
     - the private link is shown.
  4. Open the private link in a fresh context. Check:
     - the answer loads;
     - change it to Maybe, and the count drops to 0 (nothing is shown).
  5. Claim the attached list's item through the invitation.
  6. As the viewer test account, see the invitation under "Coming up" and RSVP signed in.
  7. As the owner, check that:
     - both answers show;
     - the guest's food note shows;
     - the claim is on the wish list.
  8. Cancel. The no-sign-in context shows "This party is cancelled".
- [ ] **Step 2:** Run `cd apps/web && npx playwright test e2e/invitations.spec.ts --repeat-each=5 --retries=0`. Expected: 5 passed, 0 flaky.
- [ ] **Step 3:** Commit with the message `test(e2e): invitations phone check`.

---

### Task 7: Docs

**Files:**
- `COMPETITION.md`: an "Invitations" row in the tier table: Free 1/month, Plus Unlimited, Family Unlimited.
- `design/08-security-privacy.md`:
  - **Data inventory**, adding parties and RSVPs:
    - what a guest types (name, answer, headcounts, food note);
    - food notes deleted 30 days after the party by the nightly job, and backups expiring within about 4 months;
    - the RSVP secret kept only as a hash.
  - **Cascades:**
    - diary deletion;
    - account deletion through `user_id` CASCADE;
    - a deleted wish list detaching from its invitation.
  - **Tokens in logs:** the guest's secret travels in the URL fragment and a header, so no log can hold it.
- `deploy/cloudflare.md` and `deploy/nuc.md` § Public pages:
  - **New request shapes:** RSVP `POST` bodies up to about 1 KB of JSON with free text (a food note), and the `X-Rsvp-Secret` header. Andrew should confirm no WAF rule blocks a body like `{"food_note":"no nuts, peanut allergy"}`.
  - **After the deploy:** a curl RSVP-create and delete on a test invitation, cleaned up afterwards.
- `POC_PHASE2_TODO.md` row 34: "in progress (piece 2 built, branch feat/invitations)". It moves to done after the deploy and the phone check.
- `design/09-poc-scope.md` item 20 (notifications) gains: invitation changes, cancellations and RSVPs.

- [ ] **Step 1:** Write the doc changes.
- [ ] **Step 2:** Run `make test-all`, then the dev-stack check. Expected: green, and smoke 17/0 or higher.
- [ ] **Step 3:** Commit with the message `docs: invitations: data inventory, edge checks, tier row, tracker`.

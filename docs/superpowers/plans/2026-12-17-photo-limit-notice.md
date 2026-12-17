# Row 116: photo-limit notice Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Google Photos pick that the plan's photo limit cuts short says how many photos were not added and why, instead of "No photos were picked" or nothing.

**Architecture:** A new `photo_imports.over_limit` count (migration 0042). Once the entry is full, the copy pass in `workers/photo_imports.py` keeps sorting the rest of the pick without downloading anything. The API returns the count, and `importMessage` in the web notice words it.

**Tech Stack:** FastAPI, SQLAlchemy async, Alembic, pytest; Next.js and Jest.

**Spec:** `docs/superpowers/specs/2026-12-17-photo-limit-notice-design.md`

## Global Constraints

- Notice part, exact: `N not added (Free plan: 1 photo per entry)`, with `N` a bare number, built from `PHOTO_LIMIT_NOTE` (`apps/web/src/lib/plan.ts`) minus its trailing full stop. It goes after "added" and "already on this entry" and before "videos skipped".
- Migration 0042 revises 0041. It adds an integer column, not null, server default `"0"`. The previous release must run unchanged on the new schema.
- Once the entry is full, nothing more is downloaded from Google.
- Promise to families: not touched.

## Review Focus

1. **A cancel while sorting the rest:** the loop still reads `status` on each item and stops, and the import stays `cancelled`, not `done`. Test in Task 1.
2. **A re-delivered pass** (Celery acks late): `over_limit` restarts at 0 each pass and is never double-counted. Test in Task 1.
3. **The locked check after download** (the entry filled while this photo downloaded): that photo stays in the library, is not linked, counts in `over_limit`, and no later item is downloaded. Test in Task 1.
4. **A library import** (no entry) never sets `over_limit`. Covered by the existing library tests plus one assertion in Task 1.
5. **A failed item after the entry is full** can't happen: nothing is downloaded once it's full, so `failed_names` only holds items from before. No test needed: Task 1 asserts `fake.downloads`.

---

### Setup (once, before Task 1)

The worktree has no virtualenv of its own. Link the main checkout's:

```bash
cd /home/andrew/perfect-day/.worktrees/row-116
ln -s /home/andrew/perfect-day/apps/api/.venv apps/api/.venv
ln -s /home/andrew/perfect-day/apps/web/node_modules apps/web/node_modules
```

Both are untracked and gitignored (check with `git status --short`: they must not show).

### Task 1: count picks the limit left out (API)

**Files:**
- Create: `apps/api/alembic/versions/0042_import_over_limit.py`
- Modify: `apps/api/app/models/__init__.py` (`PhotoImport`, next to `already_there`)
- Modify: `apps/api/app/workers/photo_imports.py` (`_copy`, `_set_status` log line)
- Modify: `apps/api/app/routers/v1/photo_imports.py` (`PhotoImportOut`, `_out`)
- Test: `apps/api/tests/integration/test_photo_limits.py`, `test_photo_imports.py`, `test_photo_imports_schema.py`

**Interfaces:**
- Produces: `PhotoImport.over_limit: int` and the JSON field `over_limit: int` on every photo-import response. Task 2 reads it.

- [ ] **Step 1: Write the failing tests**

In `test_photo_limits.py` (Free is the default tier there, via `_setup`):

```python
# existing test, extend its assertions:
async def test_import_worker_stops_at_room(...):
    ...
    assert (row.added_count, row.over_limit) == (1, 1)
    assert fake.downloads == ["g-item-1"]

async def test_full_entry_pick_counts_over_limit_and_downloads_nothing(client, db_session):
    # Free entry already holding one photo (attach via _attach/_new_photo as in
    # test_import_full_entry_403), then a pick started before the entry filled:
    # create the import first (_start), then attach the uploaded photo, then run.
    # Pick: _photo(1, read_fixture("sample.jpg"))
    assert (row.status, row.added_count, row.already_there, row.over_limit) == ("done", 0, 0, 1)
    assert fake.downloads == []
    r = await client.get(f"/v1/photo-imports/{imp['id']}", headers=auth)
    assert r.json()["over_limit"] == 1

async def test_part_way_pick_sorts_the_rest_without_download(client, db_session):
    # Empty Free entry; pick: photo 1, photo 2, video 3, photo 4 (fake ignores the cap).
    assert (row.added_count, row.over_limit, row.skipped_videos) == (1, 2, 1)
    assert fake.downloads == ["g-item-1"]

async def test_full_entry_counts_already_there_and_over_limit_apart(client, db_session):
    # Free entry: first import attaches photo 1. Second import, started before the
    # first copies (two tabs, as test_full_entry_still_counts_a_pick_already_on_it):
    # pick photo 1 and photo 2.
    assert (row.added_count, row.already_there, row.over_limit) == (0, 1, 1)

async def test_entry_filled_during_download_counts_that_photo(client, db_session):
    # Patch app.workers.photo_imports._entry_is_full so the unlocked check says False
    # and the locked one (lock=True) says True for the first item.
    # Pick: photo 1, photo 2.
    assert (row.added_count, row.over_limit) == (0, 2)
    assert fake.downloads == ["g-item-1"]       # photo 1 downloaded, then refused
    assert len(await _entry_photos(db_session, entry["id"])) == 0

async def test_redelivered_full_pass_does_not_double_count(client, db_session):
    # As test_import_worker_stops_at_room, then _redeliver (test_photo_imports) and run again.
    assert (row.status, row.added_count, row.over_limit) == ("done", 1, 1)

async def test_cancel_while_sorting_the_rest_stays_cancelled(client, db_session):
    # Free empty entry, pick photos 1..3. Wrap _library_photo so that on its call for
    # g-item-3 it first sets the import's status to "cancelled" (separate session).
    assert row.status == "cancelled"
```

In `test_photo_imports.py`, add `"over_limit": 0` to the exact-dict assertion near line 493 and `"over_limit"` to the key set near line 756. In the library-copy test near line 1113, assert `row.over_limit == 0`.

In `test_photo_imports_schema.py::test_photo_imports_defaults`, add `over_limit` to the `RETURNING` list and expect `0`.

- [ ] **Step 2: Run them and see them fail**

Run: `cd apps/api && .venv/bin/pytest tests/integration/test_photo_limits.py tests/integration/test_photo_imports.py tests/integration/test_photo_imports_schema.py -q`
Expected: failures on `over_limit` (no attribute or column, or missing key).

- [ ] **Step 3: Migration, model, API**

- `0042_import_over_limit.py`: `revision = "0042"`, `down_revision = "0041"`. `upgrade` adds `sa.Column("over_limit", sa.Integer(), nullable=False, server_default="0")` to `photo_imports`, and `downgrade` drops it. Docstring as 0040's: "Row 116: count Google Photos picks the plan's photo limit left out…", plus the rollback note.
- Model: `over_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")` with the comment `# Row 116: picks the plan's photo limit left out (entry imports only).`
- `PhotoImportOut.over_limit: int` (comment `# row 116: picks the plan's photo limit left out`), and `_out` passes it.
- `_set_status`'s `photo_import_finished` log gets `over_limit=imp.over_limit`.

- [ ] **Step 4: Worker**

In `_copy`:
- Reset `imp.over_limit = 0` with the other per-pass counts.
- Add a local `full = False`.
- In the loop, after the video and already-on-entry branches (both unchanged):
  - if `full`: `imp.over_limit += 1`, commit, `continue`;
  - replace each of the two `_set_status(db, imp, "done"); break` full branches with `full = True; imp.over_limit += 1; await db.commit(); continue`. In the locked branch the commit also releases the row lock.
- The pass then ends through the existing `for … else` (`done`), so a cancel still breaks out through the status check at the top of the loop.
- Update the comment block above the loop with one line for row 116.

- [ ] **Step 5: Run the tests again**

Same command as Step 2. Expected: all pass. Then `make migrate` is not needed (tests build their own schema). Run `.venv/bin/pytest tests/integration -q -k "photo"` for the neighbours.

- [ ] **Step 6: Commit**

```bash
git add apps/api
git commit -m "feat(photos): count Google Photos picks the plan's photo limit left out (row 116)"
```

### Task 2: the notice says how many were not added (web)

**Files:**
- Modify: `apps/web/src/lib/api.ts` (`PhotoImport`)
- Modify: `apps/web/src/components/PhotoImportNotice.tsx` (`importMessage`)
- Test: `apps/web/src/components/__tests__/PhotoImportNotice.test.tsx`; add `over_limit: 0` to the `PhotoImport` fixtures in `app/entries/[entryId]/__tests__/page.test.tsx` and `app/photos/__tests__/page.test.tsx`

**Interfaces:**
- Consumes: `over_limit: number` on `PhotoImport` (Task 1).

- [ ] **Step 1: Write the failing tests** (the `imp()` helper gets `over_limit: 0`)

```tsx
it('says how many the plan limit left out', async () => {
  listForEntry.mockResolvedValue([imp({ added_count: 1, over_limit: 2 })])
  // render as the neighbouring tests do
  expect(await screen.findByText('1 photo added from Google Photos · 2 not added (Free plan: 1 photo per entry)')).toBeInTheDocument()
})

it('a full entry is not "none picked"', async () => {
  listForEntry.mockResolvedValue([imp({ over_limit: 1 })])
  expect(await screen.findByText('1 photo not added (Free plan: 1 photo per entry)')).toBeInTheDocument()
  expect(screen.queryByText(/No photos were picked/)).not.toBeInTheDocument()
})

it('orders already-there, not added, then videos', async () => {
  listForEntry.mockResolvedValue([imp({ already_there: 1, over_limit: 1, skipped_videos: 1 })])
  expect(await screen.findByText('1 photo was already on this entry · 1 not added (Free plan: 1 photo per entry) · 1 video skipped')).toBeInTheDocument()
})
```

Wording rule: "`N photo(s)` not added" when no part comes before it, otherwise "`N` not added". That's how the three examples above read, matching the spec's two examples.

- [ ] **Step 2: Run them and see them fail**

Run: `cd apps/web && npx jest src/components/__tests__/PhotoImportNotice.test.tsx`
Expected: the three new tests fail. TypeScript also flags `over_limit` as unknown until `api.ts` changes.

- [ ] **Step 3: Implement**

- `PhotoImport.over_limit: number` with the doc comment `/** Picks the plan's photo limit left out (row 116); 0 for a library import. */`.
- In `importMessage`, after the `already_there` part, add: `if (imp.over_limit > 0) parts.push(`${parts.length === 0 ? plural(imp.over_limit, "photo", "photos") : imp.over_limit} not added (${PHOTO_LIMIT_NOTE.replace(/\.$/, "")})`)`. Import `PHOTO_LIMIT_NOTE` from `../lib/plan`.

- [ ] **Step 4: Run the web tests and typecheck**

Run: `cd apps/web && npx jest src/components/__tests__/PhotoImportNotice.test.tsx src/app/entries src/app/photos` then `make typecheck`
Expected: all pass, no type errors.

- [ ] **Step 5: Commit**

```bash
git add apps/web
git commit -m "feat(web): the photo notice says how many picks the plan's limit left out (row 116)"
```

### Task 3: tracker, full checks, PR

- [ ] **Step 1:** In `POC_PHASE2_TODO.md`, set row 116's status to `built 2026-12-17 (spec docs/superpowers/specs/2026-12-17-photo-limit-notice-design.md, migration 0042); PR #…`. Commit.
- [ ] **Step 2:** `make test-all`. Expected: "All checks passed."
- [ ] **Step 3:** Dev-stack check, after test-all and never at the same time: `make up`, `make migrate`, `make down`, `make up`, `make test-smoke`, `make down`. Expected: migrate reaches 0042, and smoke passes.
- [ ] **Step 4:** One whole-branch review, then fix what it finds and re-run the affected tests.
- [ ] **Step 5:** Push, open the PR, wait for CI to pass. Merge and deploy only on Andrew's go-ahead: dump the database first (`umask 077` inside the command), then `40-update.sh`. Check that the worker logs `photo_import_finished` with `over_limit` after the first pick.

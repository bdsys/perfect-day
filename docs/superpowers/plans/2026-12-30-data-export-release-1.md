# Download my data, release 1: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (Andrew: no subagents unless he asks). Steps use checkbox (`- [ ]`) syntax.

**Goal:** a page where a person downloads their data as JSON or CSV and their photos as zips, also while their account is being closed.

**Architecture:** the ticket, the turn and the zip stream of row 156 move out of `photo_download.py` into two shared modules. A new package `app/services/export/` decides what is in the export (`contents.py`), writes it as CSV (`csv_files.py`) and divides the photos over files (`files.py`). One router, one web page. Migration 0086 lets the email table take the new kind of email.

**Tech Stack:** FastAPI, SQLAlchemy async, Redis, stdlib `csv`, `json`, `zipfile`; Next.js, Jest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-30-data-export-design.md` (approved 2026-12-30)

## Global Constraints

- Own diaries whole; from shared diaries only the person's own photos and comments, and a comment only while they can open its entry.
- Other people's photos: `make_save_copy`; no place, camera or time in the file, the data, the file name or the zip's own dates.
- Never in it: other people's email addresses, guests of calendar events, food notes, `fingerprint`, tokens, hashes, keys, things in the trash.
- No file over about 500 MB: `PART_BYTES = 500_000_000`, cut between days. By year first, then in parts.
- At most 2 exports at once for everybody (`MAX_AT_ONCE = 2`), one for each person, shared with the Photos page's turn.
- Ticket: once, 300 s, in a form body, ended by "Sign out of all devices". Works for an account in its 7 days, not for one that is blocked.
- Logs: counts, bytes and seconds only. `audit_log`: action `data.export`, no choices.
- Web words: as in the design. No emails, names or ids in an address or a log line.
- Python lines up to 100; `ruff check app tests`, `mypy app`, `tests/unit` before each push.

## Review Focus

1. A photo that is only on a draft, with drafts unticked: it must turn up in "Your other photos", not vanish.
2. An entry or photo added or deleted between opening the page and pressing Download: no day may fall between two parts.
3. A diary or a person's name with `/`, `"`, an emoji or 200 characters: the file still downloads, under a sensible name.
4. The same photo on two entries, or in two diaries: once in each zip, and the data names the right file.
5. The deadline passes while the page is open: the download is refused with words, not a dead button.

---

### Task 1: Shared ticket and zip stream

**Files:** Create `apps/api/app/services/download_ticket.py`, `apps/api/app/services/zip_stream.py`. Modify `apps/api/app/services/photo_download.py`, `apps/api/app/routers/v1/photo_library.py`. Test: `tests/integration/test_photo_download.py` (keeps passing, imports adjusted), `tests/unit/test_zip_stream.py`.

**Interfaces, produces:**
- `download_ticket.make(user: User, what: BaseModel) -> str`; `download_ticket.use(db, ticket: str, kind: type[T], *, closing: bool = False) -> tuple[User, T] | None` (`closing`: an account in its 7 days may too)
- `zip_stream.PhotoFile(name, at, key, wrapped_dek, user_id, clean: bool = False, mime: str | None = None)`; `zip_stream.SmallFile(name: str, data: bytes)`
- `zip_stream.zip_parts(turn: Turn, files: Sequence[SmallFile | PhotoFile], done: Callable[[int], None] | None = None) -> AsyncIterator[bytes]` (`done` gets the bytes sent, only when it finished)
- `zip_stream.take_turn(user_id, *, shared: int | None = None) -> Turn | None`, `is_running(user_id) -> bool`, `all_busy(shared: int) -> bool`; `Turn` holds the Redis keys and is renewed and ended by `zip_parts`

- [ ] Tests first: `test_text_files_come_before_photos`, `test_a_clean_photo_has_no_exif` (JPEG with GPS in, `piexif`-free check that no GPS or `DateTimeOriginal` is left, and that a HEIC comes out as JPEG), `test_no_more_than_two_shared_turns` (third `take_turn(..., shared=2)` is None; after one ends it isn't), `test_a_ticket_for_photos_is_no_ticket_for_an_export`
- [ ] See them fail; move the code; run these and `test_photo_download.py`: all pass
- [ ] Commit

### Task 2: What is in it

**Files:** Create `apps/api/app/services/export/__init__.py`, `export/choices.py`, `export/contents.py`. Test: `tests/integration/test_export_contents.py`, `tests/unit/test_export_covers_everything.py`. Modify `tests/unit/test_entry_reads_go_through_the_rule.py`.

**Interfaces, produces:**
- `Choices(diary_ids: list[UUID], other_photos: bool, account: bool, drafts: bool, as_json: bool, as_csv: bool)`
- `async contents.build(db, user: User, choices: Choices) -> Export`; pydantic models `Export(version: Literal[1], made_at, time_zone, account: AccountX | None, friends: list[str], diaries: list[DiaryX], photos: list[PhotoX], comments_elsewhere: list[OwnCommentX])`
- `contents.photo_name(photo, zone, *, mine: bool, day: date | None) -> str`: mine `2026-12-14 12.00.05 a1b2c3d4.jpg`, undated `No date a1b2c3d4.jpg`; another's `2026-12-14 a1b2c3d4.jpg` from the first day it is on in that diary
- `contents.entries_in(diary_id, drafts: bool) -> ColumnElement[bool]`

- [ ] Tests first, with the family of `talk_helpers`: the owner gets a draft, a "Just for us" and a published entry with status; `drafts=False` leaves only published; a diary id that isn't theirs is ignored; an editor's and a viewer's export have no diary, and their own comment with the entry's day; that comment is gone once the entry is `just_us` (viewer), in the trash, or they left; no email address but their own anywhere in the JSON; no food note, no attendee; another's photo has `taken_at`, `lat`, `lon` null and `yours: false`; things in the trash are absent
- [ ] `test_export_covers_everything.py`: `IN: dict[table, set[column]]` and `OUT: dict[table, reason]` plus `OUT_COLUMNS: dict[table, dict[column, reason]]`; every column of `Base.metadata` is in exactly one
- [ ] See them fail; build; pass; commit

### Task 3: CSV

**Files:** Create `export/csv_files.py`, `export/read_me.py`. Test: `tests/unit/test_export_csv.py`.

**Interfaces:** consumes `Export`. Produces `csv_files.files(export: Export) -> list[SmallFile]` (`csv/<name>.csv`), `read_me.text(choices) -> SmallFile`.

- [ ] Tests first: a comment `=1+1`, `+1`, `-1`, `@x`, tab and return get `'` in front and a number column doesn't; the file starts with the UTF-8 mark; quotes, commas and line breaks come back the same through `csv.reader`; `entries.id` joins `comments.entry_id` and `entry_photos.entry_id`; every list in `Export` has a CSV (fails when a new list has none)
- [ ] See them fail; build; pass; commit

### Task 4: Dividing the photos over files

**Files:** Create `export/files.py`. Test: `tests/integration/test_export_files.py`.

**Interfaces, produces:**
- `Part(kind: Literal["data","diary","photos"], diary_id: UUID | None, first: date | None, until: date | None)`: `first` included, `until` not; None is open. Undated photos go with `until=None`
- `async files.overview(db, user, drafts: bool) -> Overview` (each diary: id, name, entries, photos, `files: list[FileOut]`; other photos the same); `FileOut(part, name, bytes)`
- `async files.photo_files(db, user, part, drafts, zone) -> list[PhotoFile]`
- `files.split(days: Sequence[tuple[date, int]], name: str, limit: int = PART_BYTES) -> list[...]` (pure)
- `files.safe_name(name: str) -> str`: no `/\:*?"<>|` or control characters, at most 80 characters, never empty

- [ ] Tests first: `split` under the limit gives one part open at both ends; over it one for each year; a year over it "2026, part 1"; parts touch, so every day is in exactly one; each of the Review Focus lines 1 to 4; names in the data equal names in the zips
- [ ] See them fail; build; pass; commit

### Task 5: The routes, the email, the record

**Files:** Create `apps/api/app/routers/v1/export.py`. Modify `app/main.py`, `app/middleware/rate_limit.py` (`EXPORT_LIMIT = "60/10 minutes"`), `app/services/email/templates.py` (`data_downloaded() -> Rendered`; the line about downloading in `account_restore` and `account_last_chance`), `tests/unit/test_agreement_routes.py`. Test: `tests/integration/test_export_routes.py`.

**Interfaces, produces:** `GET /v1/export?drafts=true` → `Overview` with `deletes_on`; `POST /v1/export/ticket` `{choices, part}` → `{ticket}`, or 409 `download_running`, 409 `exports_busy`; `POST /v1/export/file` (form `ticket`), 410 `download_expired`. The first two use `get_current_user_within_grace` and stand under OPEN; the last under NO_ACCOUNT.

- [ ] Tests first: whole path for the data and for a diary zip; an account in its 7 days and one that hasn't agreed may, a blocked one and one past its deadline may not; the deletion date is the same afterwards; a ticket works once and not after signing out everywhere; somebody else's diary in `part` gives 410 and no file; one email for two downloads in a day, none to an unconfirmed address; one `data.export` row in `audit_log`; nothing personal in the log line
- [ ] See them fail; build; pass; `make openapi` or whatever keeps the API list in step; commit

### Task 6: The page

**Files:** Create `apps/web/src/app/export/page.tsx`, `apps/web/src/components/ExportFiles.tsx`. Modify `lib/api.ts` (`api.export.overview/ticket/fetch`), `lib/auth-context.tsx`, `components/RestoreAccountScreen.tsx`, `app/profile/page.tsx`. Test: `app/export/__tests__/page.test.tsx`, and the existing tests of the three changed files.

- [ ] Tests first: everything starts ticked but CSV; neither JSON nor CSV: no data file; unticking a diary takes its files away; unticking drafts asks again; after a press the row says "Started. Look in your browser's downloads."; the words for each refusal; in the 7 days `/export` shows the page with the day the account goes and a way back, while `/diaries` shows the restore screen; not agreed: the page opens; Profile has the section above Delete account and the link in the delete box
- [ ] See them fail; build; pass; commit

### Task 7: In a browser, and the words

**Files:** Create `apps/web/e2e/export.spec.ts`. Modify `lib/privacyPage.ts` (and `PRIVACY_VERSION`), `design/03-api-surface.md`, `design/08-security-privacy.md` (portability row, § Data export), `design/09-poc-scope.md`, `COMPETITION.md`, `POC_PHASE2_TODO.md`.

- [ ] Browser test: Profile → page → data zip opens and has the entry; delete the account, sign in, "Download my data", download, and the restore screen still names the same day; a phone's width has no sideways scroll; axe finds nothing
- [ ] Look at the page in light and dark, on a phone and a computer
- [ ] Measure: a made-up diary of 2,000 photos: every part opens, memory, how fast `/v1/feed` is during two exports
- [ ] One review of the whole branch, fix what matters test first
- [ ] Full run (`check-split.sh`), GitHub's checks, draft pull request. **Merge and deploy only with a new yes from Andrew.**

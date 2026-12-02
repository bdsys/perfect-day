# Guest photos and "Ask for photos" (piece 3) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** People outside the diary send the parent photos without signing up, through one of two links:
- **An invitation's "Add your photos" section,** open from the party's start until its link expires.
- **An "Ask for photos" link** the parent makes for any day up to today, which works for a week.

Every photo is re-encoded on the NUC, with no location or camera data, and stored encrypted. Only the owner and editors see it, in a review queue. There each photo is added to an entry or deleted; photos left unreviewed are deleted after 30 days.

**Architecture:**
- **Reuses pieces 1 and 2:**
  - `public_links` gains the kind `'photo_request'`;
  - `/v1/public/{token}` answers for it too;
  - the same limiter, headers, log redaction and `/p/[token]` page.
- **New tables:**
  - `photo_requests`: one per "Ask for photos" link.
  - `guest_photo_senders`: a name and a secret, one per sender per link.
  - `guest_photos`: one per upload, with its status and storage keys.
- **Upload path:**
  - The request handler only checks the type, caps and window. It then stores the upload encrypted and queues a Celery job.
  - The job decrypts, re-encodes and thumbnails the photo, stores both encrypted, and deletes the upload.
  - The spec requires this: "re-encoding runs in the worker, not the request".
- **Encryption:** guest photos' data keys are wrapped with the **diary id** as the HKDF salt (`wrap_dek(dek, diary.id)`), not a user id. Guest photos belong to the diary, so an account hand-over (#93) needs no re-wrap.
- **Adding a photo to an entry** turns it into an ordinary `photos` row owned by the diary owner, with `source='guest'`. It goes through `ingest_photo`, so it counts against the owner's photos-per-entry limit and behaves like any other photo. The guest copy's objects are then deleted.
- **The sender's private link** works like the RSVP's: `/p/{token}#photos={secret}`, sent only in an `X-Photo-Secret` header.

**Tech Stack:** FastAPI, SQLAlchemy async, Alembic, Postgres 16, Pillow + pillow-heif, Celery (worker + beat), Garage (S3), slowapi, Next.js 16.4 / React, Jest, Playwright.

**Spec:** `docs/superpowers/specs/2026-11-23-invitations-and-wish-lists-design.md` (approved by Andrew 2026-11-23), § Shared foundation and § Piece 3. It builds on these, which hold the rulings this piece follows:
- **Piece 1:** `docs/superpowers/plans/2026-11-24-wish-lists.md` and the PR #100 body.
- **Piece 2:** `docs/superpowers/plans/2026-12-01-invitations-rsvp.md` and the PR #103 body.

The core goal is `design/00-vision.md`, point 3 and its exception, which already names "send me photos". Piece 4 (polls) gets its own plan after this piece ships.

## Calls for Andrew to check (behaviour he'll see; the spec leaves these open)

1. **When an invitation takes photos.** From the party's start time (diary's timezone) until its link expires (party date + 7). Before the start, the section says "You can add photos here once the party starts." A cancelled invitation takes none.
2. **Each sender gets a private link** after their first photo, like an RSVP's. It lets them see the photos they sent and delete any the parent hasn't added yet. Their phone remembers it.
3. **Where the parent reviews.** "Photos from guests" is a page per diary, linked from the diary page with a count. Each photo shows:
   - who sent it;
   - where it came from: the invitation's title, or "Asked for {day}";
   - the day it was taken, when the photo says;
   - "Deleted {date} unless you add it".
   The buttons are **Add to diary** and **Delete**.
4. **Add to diary suggests a day.** It's the day the photo was taken, or else the party's or requested day. It lists that day's entries to pick from, plus "New entry on {day}". The parent can change the day.
5. **An added photo becomes a normal diary photo.** It counts against Free's 1 photo per entry. The sender then sees it as "Kept" and can no longer delete it.
6. **Deleting an invitation keeps its waiting photos** in the review queue, marked "From a deleted invitation". The guests' answers go, as now. Turning an "Ask for photos" link off keeps its photos too.
7. **"Ask for photos" counts against the plan only while its link works** (Free 1, Plus 5, Family 10). Turning one off, or its week ending, frees the slot. Invitations' photo sections never count.
8. **Family viewers send photos only through a link,** like any guest. The in-app invitation page has no upload. Owners and editors add their own photos the normal way.
9. **Picture limits:**
   - Photos only: a video, PDF or anything else is refused.
   - A GIF keeps its first frame only.
   - Photos are kept at up to 4096 px on the long side (about 16 MP), as a JPEG.
   - A non-JPEG picture over 60 megapixels is refused. Phone photos are below that: an iPhone shoots 48 MP at most.

## Global Constraints

**Working rules**
- **Where to work:** branch `feat/guest-photos` in the worktree `.worktrees/guest-photos`, never the main checkout.
- **Git:** stage explicit paths only, never `git add -A`/`-a`. Format only the files you touched; never `ruff format` the whole tree.
- **Commits** end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- **Before reporting DONE,** run the full `make typecheck` and `make lint`, not only the focused tests.
- **New e2e specs:** run them with `--repeat-each=5 --retries=0`.
- **Building in the worktree:** use `npm run build -- --webpack`. Turbopack fails on the symlinked `node_modules`.
- **Never run Playwright and `make test-all` at the same time.**

**Names**
- **Internal names:** `photo_requests`, `guest_photo_senders`, `guest_photos`.
- **Routes:** `/v1/diaries/{id}/photo-requests`, `/v1/photo-requests/{id}`, `/v1/diaries/{id}/guest-photos` and `/v1/guest-photos/{id}`.
- **What people see:** "Ask for photos" and "Photos from guests".
- **The new `public_links.kind`** is `'photo_request'`: widen `LinkKind` and the `ck_public_links_kind` CHECK to `('wish_list','party','photo_request')`.
- **The new `photos.source`** is `'guest'`: widen `ck_photos_source` to `('google_photos','upload','guest')`, and `ingest_photo`'s `source` Literal to match.

**Schema (migration `0025_guest_photos.py`, down_revision `0024`)**
- **`photo_requests`:**
  - `id` uuid PK;
  - `diary_id` FK `diaries` ON DELETE CASCADE;
  - `day` date NOT NULL;
  - `created_by_user_id` FK `users` ON DELETE SET NULL;
  - `expires_at` timestamptz NOT NULL;
  - timestamps;
  - index `(diary_id)`.
- **`guest_photo_senders`:**
  - `id` uuid PK;
  - `diary_id` FK `diaries` ON DELETE CASCADE;
  - `party_id` FK `parties` ON DELETE SET NULL, nullable;
  - `photo_request_id` FK `photo_requests` ON DELETE SET NULL, nullable;
  - `source_kind` text NOT NULL, CHECK `IN ('party','photo_request')`, so a sender whose party is deleted still says where it came from (call 6);
  - `name` text NOT NULL;
  - `secret_hash` text NOT NULL UNIQUE;
  - `created_at`;
  - CHECK `party_id IS NULL OR photo_request_id IS NULL`.
- **`guest_photos`:**
  - `id` uuid PK;
  - `diary_id` FK `diaries` ON DELETE CASCADE;
  - `sender_id` FK `guest_photo_senders` ON DELETE CASCADE;
  - `status` text NOT NULL, CHECK `IN ('processing','ready','failed','added')`;
  - storage keys, all text nullable: `upload_s3_key`, `s3_key`, `thumbnail_s3_key`;
  - `dek_ciphertext` bytea NOT NULL;
  - `bytes` bigint;
  - `taken_at` timestamptz;
  - `photo_id` FK `photos` ON DELETE SET NULL;
  - `added_at` timestamptz;
  - timestamps;
  - indexes `(diary_id, status)` and `(sender_id)`.
- **The kind and source CHECKs** are widened in the same migration. Downgrade drops the three tables and narrows both CHECKs.

**Storage**
- **Key layout:** `guest/{diary_id}/{guest_photo_id}_upload.enc`, `guest/{diary_id}/{guest_photo_id}.enc` and `guest/{diary_id}/{guest_photo_id}_thumb.enc`.
- **Encryption:** each guest photo has its own `generate_dek()`, wrapped by `wrap_dek(dek, diary_id)`. The upload and the full image use `PURPOSE_FULL`; the thumbnail uses `PURPOSE_THUMB`. The upload's key differs from the full image's, so they never share a key and nonce under one subkey (same reasoning as S-1).
- **Diary hard delete** (`workers/hard_delete.hard_delete_diary`) scrubs the prefix `guest/{diary_id}/` the way `hard_delete_user` scrubs `{user_id}/`. A storage error stops the delete, so the hourly job retries.

**Re-encoding** (`services/guest_photos.reencode_guest_photo(data: bytes) -> tuple[bytes, datetime | None]`, sync, pure)
- **Type:** `detect_mime(data[:32])` must be in `ALLOWED_MIME`, else `UnsupportedPhoto`.
- **Pixel cap:** `Image.open` reads only the header. If the format isn't JPEG/MPO and `width * height > GUEST_MAX_PIXELS_OTHER = 60_000_000`, raise `UnsupportedPhoto` before `load()`.
- **Memory:** JPEGs get `img.draft("RGB", (GUEST_LONGEST_EDGE, GUEST_LONGEST_EDGE))` before `load()`, so they decode at a reduced scale.
- **`taken_at`:** comes from `parse_exif(data)["taken_at"]`, read before anything is stripped. Location is never kept.
- **Then:**
  1. `ImageOps.exif_transpose`;
  2. flatten transparency onto white, as `make_avatar_jpeg` does;
  3. `thumbnail((4096, 4096), LANCZOS)`;
  4. `rgb.info = {}`;
  5. save as JPEG, `quality=GUEST_JPEG_QUALITY = 90`, with no `exif`, `icc_profile` or `xmp`.
- **GIFs:** first frame only (call 9).
- **Errors:** any decode error, `Image.DecompressionBombError` included, raises `UnsupportedPhoto`.
- **Thumbnail:** `generate_thumbnail(jpeg, "image/jpeg")` (512 px).
- **The pixel check must not unpack the picture, for any format.** HEIC, WebP and AVIF go through pillow-heif or Pillow plugins. Their `Image.open` is believed to read only the header, but this hasn't been checked, so the Task 2 tests prove it per format (Review Focus 1).
- **One re-encode at a time** across all workers (side-agent finding, 2026-12-01; tracker row 52's risk opened to strangers):
  - `process_guest_photo` takes a Redis lock `guest-photo-reencode` (TTL 120 s) around the decode.
  - If the lock is held, the task retries with `countdown=5`, up to `max_retries=None`. The 15-minute stuck sweep is the backstop.
  - Worst case is one decode of at most 60 MP (about 240 MB as RGBA), never two at once on the NUC's two worker slots.
- **At most 4 guest uploads held in memory per API process.** The upload route takes `GUEST_UPLOAD_SLOTS = asyncio.Semaphore(4)` without waiting, before reading the body. If no slot is free it answers 503 `busy` with `Retry-After: 5`, and the page retries that file after 5 seconds, up to 5 times. That bounds stranger upload bodies at about 200 MB per process.
- **Constants:** `GUEST_LONGEST_EDGE = 4096`, `GUEST_MAX_PIXELS_OTHER = 60_000_000`, `GUEST_JPEG_QUALITY = 90`.

**Caps and limits** (`services/guest_photos.py`)
- **Per sender:** 20 photos per sender (`MAX_PER_SENDER`), counting every row of theirs; deleting one frees its slot. Refusal: 409 `sender_full`.
- **Per link:** 200 per party or photo request (`MAX_PER_LINK`), counted across all its senders. Refusal: 409 `link_full`.
- **Per diary:** at most 500 waiting for review (`MAX_PENDING_PER_DIARY`), counting statuses `processing` and `ready`. Refusal: 409 `diary_full`, with the copy "This diary isn't taking more photos right now."
- **File size:** at most 50 MB (`photos.MAX_BYTES`, read with `read_capped_body`): 413 `size_exceeds_limit`. A sniffed type outside `ALLOWED_MIME` gives 415 `unsupported_mime`.
- **Sender name:** 1–60 characters after trimming (`MAX_NAME_LENGTH` from parties), else 422 `invalid_name`.
- **Concurrency:** lock the diary row `FOR UPDATE` before counting, so two uploads can't both take the last slot. The upload object is stored **before** the lock and deleted if the caps refuse.
- **Rate limits** (all on `public_limiter`, `key_style="endpoint"`):
  - new `PUBLIC_UPLOAD_LIMIT = "200/hour"` on the upload route and on sender create (Andrew, 2026-12-01: a party shares one IP, and the page retries a busy file up to 5 times). The "server busy" 503 does not count against it: the upload slot is taken in a dependency, before the limiter runs;
  - `PUBLIC_WRITE_LIMIT` on photo delete;
  - `PUBLIC_READ_LIMIT` on the sender's list and thumbnail.
- **Plan limit:** new `LimitSource` `"photo_request"` and `PlanLimits.open_photo_requests`: Free 1, Plus 5, Family 10.
  - **What counts:** requests in diaries the owner owns whose link isn't revoked and whose `expires_at` is in the future.
  - **When it's checked:** on create, against the diary owner's tier. Lock the owner's `users` row first.
  - **Refusal:** `tier_limit_error(source="photo_request", limit=…, current=n, needed=n + 1)`.

**Windows and lifetimes**
- **Invitation photos are open** (`photos_open(party, diary_tz, now=None) -> bool`) while all of these hold:
  - the party is published and not cancelled;
  - `now` ≥ party start, meaning `party_date` + `start_time` in the diary's timezone;
  - `link_expired(party_date, tz)` is false.
- **A photo request:**
  - `day` must be ≤ the diary's local today; a future day gives 422 `invalid_day`. Any past day is allowed.
  - `expires_at = created_at + 7 days`.
  - Its link is live while `resolve_link` passes and `now < expires_at`.
- **Every dead state** gives 404 `link_inactive`. Uploading or making a sender while a live party's photos are not open gives 409 `photos_closed`.
- **The sender's own routes** (list, thumbnail, delete) work while the link is live, even when uploads are closed.

**Sender secret**
- **Making it:** `secrets.token_urlsafe(24)`, stored as `hash_token(secret)` and returned once, by `POST /v1/public/{token}/photo-senders`.
- **Where it travels:** the private link is `/p/{token}#photos={secret}`. The browser remembers it in localStorage `pd-photo-senders` as `{ [token]: secret }` and sends it only as `X-Photo-Secret`.
- **Scope:** a secret works only with its own link's token (looked up by hash within that link's senders); otherwise 404 `sender_not_found`.
- **Logs:** Caddy deletes `request>headers>X-Photo-Secret` in both log filter blocks of `deploy/caddy/Caddyfile.tmpl`, next to `X-Rsvp-Secret`.

**Public API** (all under `/v1/public/{token}`; methods `GET`, `POST` and `DELETE` only)
- **`GET /{token}`:**
  - party pages gain `photos_open: bool`;
  - a photo request answers `{kind: "photo_request", photo_request: {day, shared_by}}`.
- **`POST /{token}/photo-senders`** with `{name}` → 201 `{sender_id, secret}`. Only while uploads are open.
- **`POST /{token}/photos`:**
  - the body is the raw image bytes, with `X-Photo-Secret`;
  - it answers 201 `{id, status: "processing"}` and queues `process_guest_photo`.
  - The handler takes no body parameter, the same as `routers/v1/photos.upload_photo`, so the framework never spools a plaintext copy to disk.
- **`GET /{token}/photos`** with `X-Photo-Secret` → `{name, photos: [{id, status, created_at}]}`. Statuses are shown as described below.
- **`GET /{token}/photos/{id}/thumb`** with `X-Photo-Secret` → `image/jpeg`. Only for the sender's own `ready` or `added` photo with a thumbnail; else 404.
- **`DELETE /{token}/photos/{id}`** with `X-Photo-Secret` → 204, or 409 `photo_kept` once the photo has been added.

**Manager API** (owner or editor; viewers get 403 `forbidden`)
- **`GET /v1/diaries/{id}/photo-requests`:** requests whose link is still live, soonest-expiring first. Each is `{id, day, expires_at, link: {token, path}}`.
- **`POST /v1/diaries/{id}/photo-requests`** with `{day}` → 201, same shape. It checks, in this order:
  1. `ensure_diary_writable`;
  2. the display name (409 `display_name_required`, as for publishing);
  3. the plan limit.
- **`DELETE /v1/photo-requests/{id}`** → 204. It revokes the link; the row and its photos stay.
- **`GET /v1/diaries/{id}/guest-photos`** → `{photos: [GuestPhotoOut], processing: int}`:
  - `photos` lists the `ready` ones, newest first;
  - `GuestPhotoOut` = `{id, sender_name, source_kind, source_title: str | None, source_day: date | None, taken_at, suggested_date, created_at, delete_after: date}`;
  - `source_title` is the party's title, or null once it's deleted;
  - `source_day` is the request's day;
  - `suggested_date` is `taken_at`'s date in the diary's timezone, else the party date or request day, else the upload's local date;
  - `delete_after` is the upload's local date + 30.
- **`GET /v1/guest-photos/{id}/image?kind=thumb|full`** → `image/jpeg`, decrypted, managers only.
- **`POST /v1/guest-photos/{id}/add`** with exactly one of `{entry_id}` or `{entry_date}` → 201 `{entry_id, photo_id}`:
  - it needs `ensure_diary_writable` and `status == 'ready'` (else 409 `not_ready`);
  - with `entry_date`, it creates a manual draft entry the way `create_entry` does, then queues `queue_location_refresh`;
  - it calls `ensure_photo_room(entry, owner)`;
  - then `ingest_photo(owner=diary owner, data=decrypted JPEG, source="guest", taken_at_fallback=gp.taken_at)`;
  - then it sets `status='added'`, `photo_id`, `added_at` and the `EntryPhoto` row, and commits;
  - **after** the commit it deletes the guest copy's objects and clears its keys.
- **`DELETE /v1/guest-photos/{id}`** → 204. It deletes the objects, then the row.
- **Counts:** `party_out` for managers gains `guest_photo_count` (waiting photos from that party's senders).
- **The waiting banner** (Andrew, 2026-12-01: "Banner + 30 days"; nothing alerts the parent until notifications exist):
  - `DiaryOut` (both `GET /v1/diaries` and `GET /v1/diaries/{id}`) gains `guest_photos: GuestPhotosWaitingOut | None`.
  - Its shape is `{waiting: int, first_delete_after: date}`.
  - It's set only for the owner and editors, and only when at least one photo is `ready`.
  - `first_delete_after` is the oldest waiting photo's `delete_after`.
  - Build it in one grouped query over the listed diaries, not one query per diary.

**Worker and beat** (`app/workers/guest_photos.py`, added to `celery_app` `include`)
- **`process_guest_photo(guest_photo_id: str)`:** reads the row; does nothing unless `status == 'processing'`. Then:
  1. Fetch and decrypt the upload, then `reencode_guest_photo` it.
  2. Encrypt and store the full image and thumbnail.
  3. Set `taken_at`, `bytes` and `status='ready'`, and delete the upload.
  4. On `UnsupportedPhoto`: delete the upload and set `status='failed'`.
  5. It must be safe to run twice.
- **`sweep_guest_photos` (beat, every 10 minutes):**
  - (a) Re-queue `processing` rows older than 15 minutes.
  - (b) Delete every guest photo older than 30 days, whatever its status: objects first, then rows.
  - (c) Delete senders with no photos left, created over 30 days ago.

**Read-only diaries**
- **Blocked:** making a photo request, and adding a photo to an entry.
- **Allowed:** uploads through existing links (spec § Shared foundation), deleting, turning a link off, and viewing.

**Never shown on a public page**
- the diary's name, `subject_name`, entries or diary photos;
- any other sender's name or photos;
- an email address as a name.
A sender sees only their own photos.

**Copy fixed by the spec or these calls**
- **Section heading:** "Add your photos".
- **Privacy line:**
  - with `shared_by`: "Only {shared_by} and the people helping keep this diary will see your photos. They may be added to a private family diary."
  - without it: "Only the family who asked will see your photos. They may be added to a private family diary."
  - Never use a pronoun for the parent.
- **Before the start:** "You can add photos here once the party starts."
- **The sender's link line:** "Keep this link to see or delete the photos you sent:", then a Copy button and "Don't share it: it opens the photos you sent."
- **The sender's statuses:**
  - `processing`: "Getting ready…";
  - `failed`: "We couldn't use this one.";
  - `added`: "Kept";
  - `ready`: no label; a Delete button.
- **Errors:**
  - `diary_full`: "This diary isn't taking more photos right now."
  - `sender_full`: "You've sent 20 photos, the most one person can send here."
  - `link_full`: "This page has all the photos it can take."
  - 415: "That file isn't a photo we can use."
  - 413: "That photo is over 50 MB."
  - `photos_closed`: "Photos can't be added here any more."
- **Photo request page:** "{shared_by} asked for your photos" (fallback "You've been asked for your photos"), then "From {EEE d MMM}".
- **Link previews:** `Share your photos · {EEE d MMM}`. A party keeps its piece 2 preview.
- **Manager pages:**
  - "Ask for photos" page, field "Which day?", button "Make link";
  - each open link shows "Works until {EEE d MMM}";
  - "Photos from guests", with "Photos from guests ({n})" on the diary page;
  - "Deleted {EEE d MMM} unless you add it";
  - "From a deleted invitation";
  - **the waiting banner**, at the top of the diary page and on each diary's card in the diary list:
    - the text: "{n} photo{s} from guests {is/are} waiting. The first is deleted {EEE d MMM}.";
    - a "Review" link to "Photos from guests";
    - it's shown when `diary.guest_photos` is set, so managers only;
  - "Asked for {EEE d MMM}";
  - buttons "Add to diary", "New entry on {EEE d MMM}" and "Delete";
  - delete confirm: "Delete this photo? It can't be brought back."
- **Plan note:** for `photo_request`: "Your plan keeps {n} photo request{s} open at a time. Turn one off, or wait for one to end."
- **Dates:** every date on screen goes through `formatListDate`.

**Before the PR**
- Run `make test-all`, then the dev-stack check: `make up`, `make migrate`, `make down`, `make up`, `make test-smoke`, `make down`. Never run them at the same time.

**Before the deploy**
- **Pre-deploy dump:** migration 0025 runs, so take a pre-deploy dump first.
- **Andrew's OK:** the deploy needs his explicit OK.
- **The edge must let 50 MB uploads through.** Cloudflare Free allows 100 MB request bodies. The FortiGate's body limit is unknown: Task 7 adds a check to `deploy/nuc.md`.

## Review Focus

1. **A picture built to exhaust memory** (a decompression bomb, or a 30000×30000 PNG of a few hundred KB).
   - It must be refused before `load()`, and the worker must stay up.
   - Tested in Task 2 with a crafted PNG header over 60 MP, and `Image.MAX_IMAGE_PIXELS` left at Pillow's default.
   - Also tested for small real HEIC, WebP and AVIF files, with `GUEST_MAX_PIXELS_OTHER` patched to 100: each is refused with `load()` never called.
   - Also tested: two `process_guest_photo` runs never decode at the same time (the lock), and a 5th concurrent upload in one process gets 503 `busy`.
2. **Location or camera data surviving.**
   - A JPEG with GPS, Make and Model, and a HEIC with XMP, must come out with an empty `getexif()` and no `xmp` or `icc_profile` in `info`.
   - The added `photos` row must have `lat`/`lon` NULL.
   - Tested in Tasks 2 and 3; checked again on the phone (spec check 3).
3. **Two uploads racing for the last slot** (the 20th per sender, the 200th per link, the 500th per diary).
   - Exactly one wins, and the loser's stored upload object is deleted.
   - Tested in Task 2 with two concurrent sessions.
4. **Storage left behind.** Each of these must leave no `guest/{diary_id}/` object, checked by listing the bucket prefix in tests:
   - a refused upload;
   - a failed re-encode;
   - a sender's delete;
   - the parent's delete;
   - an add;
   - the 30-day sweep;
   - a diary hard delete.
   Tested in Tasks 2 and 3.
5. **The timezone edge of the invitation window and the request's day.**
   - Use a diary in `Pacific/Auckland` at the server's UTC evening.
   - Photos open at the local start time, not UTC's.
   - A request for local "today" is accepted, and local "tomorrow" is refused.
   - Tested in Tasks 1 and 2 with `now=`.

---

### Task 0: Branch setup

- [ ] **Step 1:** The worktree `.worktrees/guest-photos` on branch `feat/guest-photos` (from `origin/main` at 92c4fd2) already holds this plan. Confirm with `git -C .worktrees/guest-photos log --oneline -1`; Expected: the plan commit.
- [ ] **Step 2:** `make test` in the worktree. Expected: green (the known `test_http_logging` order effect appears only in a bare `pytest -q`).

### Task 1: Schema, photo requests and the plan limit

**Files:**
- Create: `apps/api/alembic/versions/0025_guest_photos.py`, `apps/api/app/services/photo_requests.py`, `apps/api/app/routers/v1/photo_requests.py`, `apps/api/tests/integration/test_photo_requests.py`
- Modify: `apps/api/app/models/__init__.py` (three models; widen `Photo` CHECK), `apps/api/app/services/public_links.py` (`LinkKind`), `apps/api/app/services/tier.py` (`LimitSource`, `open_photo_requests`), `apps/api/app/routers/v1/__init__.py` (include router), `apps/api/app/services/photo_ingest.py` (`source` Literal), `apps/api/app/workers/hard_delete.py` (prefix scrub)

**Interfaces:**
- **Produces:**
  - **Models:** `PhotoRequest`, `GuestPhotoSender` and `GuestPhoto`, with the columns in Global Constraints.
  - **Plan limit:** `ensure_photo_request_allowed(db, diary, now=None) -> None`.
  - **Liveness:** `request_live(req: PhotoRequest, now=None) -> bool`.
  - **Loading:** `load_request(db, request_id) -> PhotoRequest` (404 `not_found`).
  - **Serializing:** `photo_request_out(db, req) -> PhotoRequestOut` (`{id, day, expires_at, link}`).
  - **Constants:** `PHOTO_REQUEST_DAYS = 7`.

- [ ] **Step 1: Write the failing tests** in `test_photo_requests.py`:
  - `test_owner_makes_request_and_gets_link`: POST `{day: today}` → 201; `link.path == f"/p/{token}"`; `expires_at - created ≈ 7 days`.
  - `test_future_day_refused_in_diary_timezone`: diary `Pacific/Auckland`; `now` = 2026-12-01 20:00 UTC (02 Dec 09:00 local). `day=2026-12-02` → 201, and `day=2026-12-03` → 422 `invalid_day`.
  - `test_free_has_one_open_request`: Free owner. The 2nd create gives 403 `tier_limit` with `source == "photo_request"`. After `DELETE /v1/photo-requests/{id}`, a create → 201.
  - `test_expired_request_frees_slot`: with `now` 8 days later, a create → 201.
  - `test_plus_five_family_ten`: the 6th and 11th creates are refused.
  - `test_viewer_cannot_make_or_list`: 403 `forbidden`.
  - `test_editor_makes_request_counts_on_owner_plan`.
  - `test_display_name_required`: 409 `display_name_required`.
  - `test_read_only_diary_blocks_create`.
  - `test_list_shows_only_live_requests`: a revoked one and an expired one are absent.
  - `test_hard_delete_diary_scrubs_guest_prefix`: put two objects under `guest/{diary_id}/`, run `hard_delete_diary`, list the prefix → empty.
- [ ] **Step 2:** Run `cd apps/api && pytest tests/integration/test_photo_requests.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3:** Write the migration and models as in Global Constraints. Then write the service and router. The plan-limit count mirrors `ensure_party_allowed`, but counts live requests instead of the month's.
- [ ] **Step 4:** Run `pytest tests/integration/test_photo_requests.py tests/integration/test_parties.py tests/integration/test_public_links.py -q`, then `alembic upgrade head && alembic downgrade -1 && alembic upgrade head` against the test database. Expected: PASS; the migration round-trips.
- [ ] **Step 5:** `make typecheck && make lint`, then commit `feat(api): photo requests, guest photo tables and the open-requests plan limit`.

### Task 2: Guest uploads: the public API, re-encoding and the worker

**Files:**
- Create: `apps/api/app/services/guest_photos.py`, `apps/api/app/workers/guest_photos.py`, `apps/api/tests/unit/test_guest_reencode.py`, `apps/api/tests/integration/test_public_guest_photos.py`
- Modify: `apps/api/app/routers/v1/public.py`, `apps/api/app/middleware/rate_limit.py` (`PUBLIC_UPLOAD_LIMIT`), `apps/api/app/services/parties.py` (`photos_open`), `apps/api/app/workers/celery_app.py` (`include`), `deploy/caddy/Caddyfile.tmpl`, `scripts/nuc/tests/edge-client-ip.test.sh`

**Interfaces:**
- **Consumes:** Task 1's models, and `PhotoRequest`/`request_live`.
- **Produces:**
  - **Re-encoding:** `reencode_guest_photo(data: bytes) -> tuple[bytes, datetime | None]`.
  - **Windows:** `photos_open(party, diary_tz, now=None) -> bool` (in `services/parties.py`).
  - **Senders and uploads:**
    - `create_sender(db, diary, *, party: Party | None, request: PhotoRequest | None, name: str) -> tuple[GuestPhotoSender, str]`;
    - `store_upload(db, diary, sender, data: bytes) -> GuestPhoto` (does the caps, the lock and the object; doesn't commit);
    - `own_sender(db, *, party_id | request_id, secret) -> GuestPhotoSender` (404 `sender_not_found`).
  - **Storage helpers:** `delete_guest_objects(gp) -> None` (sync), `load_guest_image(gp, kind) -> bytes` (sync).
  - **Celery task:** `app.workers.guest_photos.process_guest_photo`, its async body `process_guest_photo_now(guest_photo_id: uuid.UUID) -> None`, and `queue_guest_photo(id)`.

- [ ] **Step 1: Write the failing unit tests** (`test_guest_reencode.py`, using images made in the test with Pillow):
  - `test_jpeg_gps_and_camera_stripped_taken_at_kept`: a JPEG with GPS, Make, Model and DateTimeOriginal `2026:11:28 14:05:00` plus OffsetTimeOriginal `+13:00`. The output's `getexif()` is empty, `"icc_profile" not in info` and `"xmp" not in info`, and `taken_at == datetime(2026,11,28,14,5, tzinfo=+13:00)`.
  - `test_rotated_jpeg_is_upright`: Orientation 6 on a 200×100 image → output 100×200.
  - `test_long_side_capped_at_4096`: 6000×3000 → 4096×2048.
  - `test_png_with_alpha_flattened_white`: a transparent pixel comes out (255,255,255).
  - `test_png_over_60mp_refused_before_decode`: a PNG header claiming 8000×8000 → `UnsupportedPhoto`, with `Image.Image.load` patched to fail the test if called.
  - `test_heic_webp_avif_size_read_without_decode` (parametrized): a small real file of each type, with `GUEST_MAX_PIXELS_OTHER` patched to 100 → `UnsupportedPhoto`, and the format's `load` patched to fail the test if called. If one format cannot be checked without decoding, stop and report: that format must then be refused for guests. That is a ruling for Andrew, not a silent change.
  - `test_not_an_image_refused`: `b"%PDF-1.7…"` → `UnsupportedPhoto`.
  - `test_truncated_jpeg_refused`.
  - `test_gif_first_frame_only`.
- [ ] **Step 2: Write the failing integration tests** (`test_public_guest_photos.py`; tests patch `queue_guest_photo` as the scan tests patch `scan_diary.delay`, then await `process_guest_photo_now(id)`, the task's async body, directly):
  - **The invitation window:**
    - `test_party_photos_closed_before_start_open_after`: diary `Pacific/Auckland`, `start_time 14:00` local; at 13:59 local → 409 `photos_closed`; at 14:00 → 201.
    - `test_cancelled_party_takes_no_photos`: 409 `photos_closed`.
    - `test_expired_party_link_dead`: party date + 8 → 404 `link_inactive`.
  - **Uploading and the sender's own view:**
    - `test_request_upload_round_trip`: make a sender → upload a JPEG → after processing, `GET /photos` lists it as `ready`, and `GET /photos/{id}/thumb` → 200 `image/jpeg`.
    - `test_upload_rejects_non_image_415_and_stores_nothing`: the bucket prefix stays empty.
    - `test_upload_over_50mb_413`.
  - **Caps:**
    - `test_sender_cap_20`;
    - `test_link_cap_200` (set `MAX_PER_LINK` lower with monkeypatch for speed);
    - `test_diary_pending_cap_500` (same).
    - Each refusal leaves no new object.
    - `test_concurrent_last_slot`: two sessions race for the 20th photo → one 201, one 409 `sender_full`, and exactly 20 rows and 20 objects.
  - **The secret:**
    - `test_secret_from_other_link_404`;
    - `test_secret_in_query_string_ignored` (`?x_photo_secret=` → 404 `sender_not_found`).
    - `test_sender_sees_only_own_photos`: two senders on one link; each list shows only their own.
  - **Deleting:** `test_sender_delete_removes_objects`, and `test_sender_cannot_delete_added_photo` (409 `photo_kept`; set `status='added'` directly).
  - **The worker:**
    - `test_failed_reencode_marks_failed_and_deletes_upload`.
    - `test_worker_is_idempotent`: running `process_guest_photo` twice stores one copy, and the upload is gone.
  - **The public page:**
    - `test_public_page_photo_request_shape`: `{kind: "photo_request", photo_request: {day, shared_by}}`, with no diary name.
    - `test_party_page_photos_open_flag`.
  - **Memory bounds:**
    - `test_reencode_lock_single_flight`: with the lock held, `process_guest_photo` retries and does not decode.
    - `test_fifth_concurrent_upload_gets_busy_503`: four uploads hold a slot, and the fifth gets 503 `busy` with `Retry-After: 5`.
  - **Encryption:** `test_hand_over_needs_no_rewrap`: change `diary.owner_user_id` to another user; `load_guest_image` still decrypts.
- [ ] **Step 3: Write the failing edge test.** In `scripts/nuc/tests/edge-client-ip.test.sh`, send `X-Photo-Secret: sentinel-photo-…` and assert the sentinel is absent from the access log, the same as the `X-Rsvp-Secret` check.
- [ ] **Step 4:** Run `pytest tests/unit/test_guest_reencode.py tests/integration/test_public_guest_photos.py -q` and `make test-scripts`. Expected: FAIL.
- [ ] **Step 5: Implement**, following Global Constraints. Points the tests leave open:
  - **Where the pixel check goes:** after `Image.open` and before `draft`/`load`.
  - **The upload route** reads `read_capped_body`, sniffs the type, resolves the link and the sender, then calls `store_upload`. It commits, then calls `queue_guest_photo`.
  - **Where the window and liveness checks go:** in a `_live_target(db, token) -> tuple[Party | PhotoRequest, Diary]` helper beside `_live_party`.
  - **Caddy:** add the `X-Photo-Secret` delete lines to **both** filter blocks.
- [ ] **Step 6:** Run the Step 4 commands, then `pytest tests/integration/test_public_party.py tests/integration/test_public_rate_limit.py -q`. Expected: PASS.
- [ ] **Step 7:** `make typecheck && make lint`, then commit `feat(api): guest photo uploads, re-encoding worker and sender links`.

### Task 3: The review queue, adding to entries and the 30-day sweep

**Files:**
- Create: `apps/api/app/routers/v1/guest_photos.py`, `apps/api/tests/integration/test_guest_photo_review.py`
- Modify: `apps/api/app/routers/v1/diaries.py` (`DiaryOut.guest_photos`), `apps/api/app/services/guest_photos.py`, `apps/api/app/workers/beat_tasks.py`, `apps/api/app/workers/celery_app.py` (beat entry `sweep-guest-photos`, `timedelta(minutes=10)`), `apps/api/app/services/parties.py` (`guest_photo_count` in the manager's `party_out`), `apps/api/app/routers/v1/__init__.py`

**Interfaces:**
- **Consumes:** Task 2's `load_guest_image` and `delete_guest_objects`, and the existing `ingest_photo`, `ensure_photo_room`, `ensure_diary_writable` and `queue_location_refresh`.
- **Produces:**
  - **Adding:** `add_to_entry(db, gp, diary, *, entry_id: uuid.UUID | None, entry_date: date | None) -> tuple[Entry, Photo]`.
  - **Sweeping:** `sweep(db, now=None) -> dict[str, int]`, returning `{"requeued": n, "expired": n, "senders": n}`.
  - **Serializing:** `guest_photo_out(gp, diary) -> GuestPhotoOut`.

- [ ] **Step 1: Write the failing tests** (`test_guest_photo_review.py`):
  - **Listing:**
    - `test_manager_lists_ready_photos_with_source`: party, request and deleted-party senders show `source_title` = the title, `source_day` = the day, and `source_title is None` with `source_kind == "party"`, respectively.
    - `test_viewer_403`.
    - `test_suggested_date_prefers_taken_at_in_diary_tz`.
    - `test_delete_after_is_upload_plus_30`.
  - **Adding:**
    - `test_add_to_existing_entry`: 201; the `photos` row has `source == "guest"`, `user_id == diary.owner_user_id` and `lat is None`; the guest objects are gone; `status == "added"`.
    - `test_add_to_new_entry_date` creates a manual draft entry on that date.
    - `test_add_respects_free_photo_limit`: Free, entry already has 1 photo → 403 `tier_limit` with `source == "photo"`, and the guest photo stays `ready`.
    - `test_add_blocked_on_read_only_diary`.
    - `test_add_not_ready_409`.
  - **Deleting:** `test_manager_delete_removes_objects_and_row`.
  - **The sweep:**
    - `test_sweep_deletes_after_30_days_any_status`: day 29 kept, day 31 deleted.
    - `test_sweep_requeues_stuck_processing`.
    - `test_sweep_removes_empty_old_senders`.
  - **Deleting the source:**
    - `test_deleting_party_keeps_waiting_photos` (call 6);
    - `test_turning_request_off_keeps_photos`.
  - **The invitation page:** `test_party_out_guest_photo_count_managers_only`.
  - **The banner data:**
    - `test_diary_out_guest_photos_waiting_managers_only`: a viewer gets `null`; the owner and an editor get `{waiting, first_delete_after}`, where `first_delete_after` is the oldest ready photo's upload date + 30 in the diary's timezone.
    - `test_diary_out_guest_photos_null_when_none_ready`: only `processing`, `failed` and `added` photos present → `null`.
    - `test_diary_list_guest_photos_one_query`: the count is built in a single grouped query, checked with SQLAlchemy's `before_cursor_execute` event.
- [ ] **Step 2:** Run `pytest tests/integration/test_guest_photo_review.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** In `add_to_entry`:
  1. Lock the guest photo row `FOR UPDATE`.
  2. Check that it's `ready`.
  3. Run `ensure_photo_room` **before** `ingest_photo`.
  4. Commit.
  5. Then delete the objects.
- [ ] **Step 4:** Run `pytest tests/integration/test_guest_photo_review.py tests/integration/test_parties.py tests/integration/test_photos*.py -q`. Expected: PASS.
- [ ] **Step 5:** `make typecheck && make lint`, then commit `feat(api): review queue for guest photos and the 30-day sweep`.

### Task 4: Web: sending photos (public pages)

**Files:**
- Create: `apps/web/src/components/GuestPhotoUpload.tsx`, `apps/web/src/app/p/[token]/PublicPhotoRequest.tsx`, `apps/web/src/lib/guestPhotoErrors.ts`, and tests `apps/web/src/components/__tests__/GuestPhotoUpload.test.tsx`, `apps/web/src/app/p/__tests__/PublicPhotoRequest.test.tsx`
- Modify: `apps/web/src/lib/publicApi.ts` (the `photo_request` kind, `photos_open`), `apps/web/src/app/p/[token]/page.tsx` (dispatch and preview title), `apps/web/src/app/p/[token]/PublicInvitation.tsx` (the section)

**Interfaces:**
- **Consumes:** Task 2's public routes.
- **Produces:** `GuestPhotoUpload({ token, sharedBy, open, closedNote }: { token: string; sharedBy: string | null; open: boolean; closedNote?: string })`.

- [ ] **Step 1: Write the failing Jest tests:**
  - `asks_for_name_once_then_uploads_each_file_in_order`: picking 3 files makes one `photo-senders` POST, then 3 sequential `photos` POSTs; shows "Sending 2 of 3…".
  - `remembers_secret_and_reads_fragment`: `#photos=abc` is stored under `pd-photo-senders[token]`, then `history.replaceState` clears the hash.
  - `shows_private_link_with_copy_after_first_upload`: the text contains `#photos=`, plus "Don't share it: it opens the photos you sent."
  - `status_labels`: "Getting ready…", "We couldn't use this one.", "Kept" (no Delete button), and a Delete button on `ready`.
  - `maps_errors_to_copy`: every error in Global Constraints maps to its copy.
  - `retries_busy_503_after_5s_up_to_5_times`: then shows "Too many photos are arriving right now. Please try again in a minute."
  - `closed_party_shows_before_start_note`.
  - `privacy_line_uses_name_without_pronoun`.
  - `PublicPhotoRequest_renders_heading_and_day`.
  - `preview_title_for_photo_request` is `Share your photos · {EEE d MMM}`.
- [ ] **Step 2:** Run `cd apps/web && npx jest GuestPhotoUpload PublicPhotoRequest publicPage -i`. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - **Files:** use `<input type="file" accept="image/*" multiple>`.
  - **Uploads:** send each file as the raw body with `Content-Type: application/octet-stream` and `X-Photo-Secret`, one at a time.
  - **Thumbnails:** fetch them with the header and show them as object URLs, revoked on unmount.
  - **The API address:** the browser calls the API with the same base the RSVP form uses.
- [ ] **Step 4:** Run the Step 2 command plus `npx jest PublicInvitation -i`. Expected: PASS.
- [ ] **Step 5:** `make typecheck && make lint`, then commit `feat(web): guests send photos from an invitation or a photo request link`.

### Task 5: Web: "Ask for photos" and "Photos from guests"

**Files:**
- Create: `apps/web/src/app/diaries/[diaryId]/photo-requests/page.tsx`, `apps/web/src/app/diaries/[diaryId]/guest-photos/page.tsx`, `apps/web/src/components/GuestPhotoCard.tsx`, and tests under the matching `__tests__/` folders
- Modify: `apps/web/src/lib/api.ts` (`api.photoRequests`, `api.guestPhotos`), `apps/web/src/lib/plan.ts` (`case 'photo_request'`), `apps/web/src/app/diaries/[diaryId]/page.tsx` (managers: "Ask for photos", "Photos from guests ({n})" and the waiting banner), the diary list page that renders diary cards (the waiting banner on each card), `apps/web/src/app/diaries/[diaryId]/invitations/[partyId]/page.tsx` (a "{n} photos from guests" link when n > 0)

**Interfaces:**
- **Consumes:** Task 1's and Task 3's routes, and the existing `PublicLinkBox`, `DisplayNameForm`, `formatListDate` and the entries list (`from`/`to`).
- **Produces:** the pages only.

- [ ] **Step 1: Write the failing Jest tests:**
  - **The diary page:**
    - `diary_page_shows_links_for_managers_only`;
    - `count_shows_only_when_waiting`.
    - `waiting_banner_on_diary_page_and_list`: "2 photos from guests are waiting. The first is deleted Sat 3 Jan." ("1 photo … is waiting" for one), with a Review link; absent when `guest_photos` is null.
  - **"Ask for photos":**
    - `ask_for_photos_day_input_max_is_diary_today`;
    - `ask_for_photos_shows_link_box_and_works_until`;
    - `turn_off_asks_first`;
    - `plan_limit_note` gives the copy in Global Constraints;
    - `display_name_prompt_then_make_link`.
  - **"Photos from guests":**
    - `review_card_shows_sender_source_and_delete_date`;
    - `add_lists_entries_on_suggested_day_and_new_entry_option`;
    - `changing_day_reloads_entries`;
    - `free_photo_limit_error_shown_on_add`;
    - `delete_asks_first`;
    - `deleted_invitation_label`.
- [ ] **Step 2:** Run `npx jest photo-requests guest-photos GuestPhotoCard -i`. Expected: FAIL.
- [ ] **Step 3: Implement.** Load thumbnails with a hook modelled on `usePhotoBlob` that calls `api.guestPhotos.image(id, 'thumb')`.
- [ ] **Step 4:** Run the Step 2 command plus `npx jest diaries -i`. Expected: PASS.
- [ ] **Step 5:** `make typecheck && make lint`, then commit `feat(web): ask for photos and review photos from guests`.

### Task 6: End to end: the phone check, automated

**Files:**
- Create: `apps/web/e2e/guest-photos.spec.ts`, `apps/web/e2e/fixtures/gps.jpg`

- [ ] **Step 1: Make the fixture.** It's a 1200×900 JPEG with GPS 37.7749,-122.4194, Make "TestCam" and DateTimeOriginal `2026:11:28 14:05:00`. Make it with the API venv's Pillow and commit the file. Put the one-off command in the commit message.
- [ ] **Step 2: Write the spec**, with these tests:
  - **(a) Invitation photos.** The owner publishes an invitation dated today with start `00:00`. A signed-out context opens the link, gives a name and uploads `gps.jpg`. It waits for "Getting ready…" to clear and sees the private link.
  - **(b) Review and add.** The owner opens "Photos from guests" and sees the sender's name. They add the photo to a new entry on the suggested day. The entry shows the photo. The API `GET /v1/entries/{id}` photo has `lat === null`, and `GET /v1/photos/{id}?kind=original` bytes contain no `GPS` and no `TestCam`.
  - **(c) Ask for photos.** The owner makes a request for yesterday. A signed-out context uploads two files. The owner deletes one and adds the other.
  - **(d) The sender's delete.** The sender deletes their own photo before the owner sees it. It's gone from the owner's queue.
- [ ] **Step 3:** `npx playwright test e2e/guest-photos.spec.ts --repeat-each=5 --retries=0`. Expected: 20 passed.
- [ ] **Step 4:** Commit `test(e2e): guest photos from an invitation and a photo request`.

### Task 7: Docs

**Files:**
- Modify: `design/08-security-privacy.md` (data inventory), `COMPETITION.md` (tier table), `deploy/cloudflare.md` and `deploy/nuc.md` (§ Public pages), `POC_PHASE2_TODO.md` (rows 34 and 33)

- [ ] **Step 1: `design/08-security-privacy.md`.** Add guest photos and senders to the inventory:
  - what's stored: a name, the re-encoded photo with no metadata, the taken-at time;
  - encrypted under a diary-salted key;
  - who sees them: owner and editors;
  - retention: 30 days unless added, plus the backup window;
  - the sender secret only in a header and a fragment;
  - `X-Photo-Secret` redacted.
- [ ] **Step 2: `COMPETITION.md`.** Add an "Ask for photos (open at a time)" row: Free 1, Plus 5, Family 10.
- [ ] **Step 3: The edge docs.** Add to the checklists:
  - `POST /v1/public/{token}/photos` with a body up to 50 MB must reach the API;
  - the FortiGate's request-body limit, to check on policy 35's profiles;
  - `X-Photo-Secret` must be absent from edge logs.
- [ ] **Step 4: `POC_PHASE2_TODO.md`.**
  - Row 34: "in progress (piece 3 built, branch `feat/guest-photos`)".
  - Row 33's stale status: "**live** 2026-11-18 (PR #71); awaiting Andrew's rename check".
- [ ] **Step 5:** Commit `docs: guest photos in the privacy inventory, plan table and edge checklists`.

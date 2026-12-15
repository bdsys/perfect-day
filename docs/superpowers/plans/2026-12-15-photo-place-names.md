# Name the place when it comes from a photo Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An entry whose place comes from a photo shows the nearest town from an offline GeoNames list kept in Postgres, e.g. "📍 Everett, Washington (From a photo)", and never a bare "From a photo".

**Architecture:** A `places` table (GeoNames `cities1000`, about 130,000 towns, each with a map-square `cell`) and a one-row `place_list_status`. `nearest_place()` reads squares ring by ring until the nearest town is certain. A worker job loads the copy shipped in the API image when the table is empty and downloads a fresh copy when the list is older than `PLACE_LIST_MAX_AGE_DAYS`. `_choose_place` names photo places; `entries.location_far` carries the "further than 25 km" note to the web.

**Tech Stack:** FastAPI, async SQLAlchemy, Alembic, Celery beat, httpx, Next.js 16, Jest, pytest with testcontainers.

**Spec:** `docs/superpowers/specs/2026-12-15-photo-place-names-design.md`

## Global Constraints

- No photo coordinates leave the NUC: `nearest_place` reads only Postgres; no HTTP client is used in a lookup.
- Format: US → "Name, State" (admin1 name); elsewhere → "Name, Country". Web adds " (From a photo)", or " (From a photo; closest location found, further than 25 km away)" when `far`.
- Far threshold: 25 km, great-circle distance.
- "From a photo" alone never shows; a photo place with no name shows no place line.
- Setting `PLACE_LIST_MAX_AGE_DAYS`, default 30; `0` turns refreshing off (an empty table still loads the shipped copy).
- Download from `https://download.geonames.org/export/dump/`: `cities1000.zip`, `admin1CodesASCII.txt`, `countryInfo.txt`. A downloaded list replaces the table only if it parses and has at least 100,000 towns.
- A failed refresh keeps the old list, records why, and is retried no sooner than 24 hours later.
- Credit: "Place names: GeoNames" linking `https://www.geonames.org/`, shown next to a photo place name (CC BY 4.0).
- Shipped copy: downloaded by the API image build into `/app/data/geonames`; a failed download never fails the build.
- Nothing about families is sent with the download.

## Review Focus

1. **Antimeridian and poles:** a photo near longitude ±180 (Fiji) or above 85° must not crash and must find the town across the line. Test in Task 1.
2. **Empty table:** before the first load, a photo entry gets no name and the API returns `name: null`; the web shows no place line. Tests in Tasks 1 and 2.
3. **A parent-set place:** never renamed by the photo lookup or by the backfill after a load. Test in Task 3.
4. **A truncated or HTML download** (GeoNames returns an error page): rejected, old list kept, error recorded. Test in Task 3.
5. **Two workers running the refresh at once** (beat plus a redelivery): one load at a time; the other does nothing. Test in Task 3.

---

### Task 1: The town list and the nearest-town lookup

**Files:**
- Create: `apps/api/alembic/versions/0037_places.py` (revision `"0037"`, down `"0036"`)
- Create: `apps/api/app/services/places.py`
- Modify: `apps/api/app/models/__init__.py` (`Place`, `PlaceListStatus`; `Entry.location_far`)
- Create: `apps/api/tests/fixtures/geonames/cities1000.txt`, `admin1CodesASCII.txt`, `countryInfo.txt` (a handful of real rows: Everett, Seattle, Mill Creek (WA), Paris (FR), Suva (FJ), Taveuni's Waiyevo (FJ, lon 179.99), Apia (WS, lon -171.77))
- Test: `apps/api/tests/unit/test_places.py`, `apps/api/tests/integration/test_places.py`

**Interfaces:**
- Produces:
  - Tables: `places(geonameid int PK, name text NOT NULL, lat float8 NOT NULL, lon float8 NOT NULL, region text NOT NULL, country_code varchar(2) NOT NULL, population bigint NOT NULL, cell int NOT NULL, INDEX on cell)`; `place_list_status(id smallint PK CHECK id=1, source_date date, loaded_at timestamptz, row_count int, last_error text, last_error_at timestamptz)`; `entries.location_far boolean NOT NULL DEFAULT false`.
  - `FAR_KM = 25.0`
  - `def cell_of(lat: float, lon: float) -> int` — `(floor(lat*10) + 900) * 3600 + (floor(lon*10) + 1800) % 3600`
  - `@dataclass(frozen=True) class PlaceRow: geonameid: int; name: str; lat: float; lon: float; region: str; country_code: str; population: int`
  - `def iter_place_files(directory: Path) -> Iterator[PlaceRow]` (streams rows, so a load never holds the whole list in memory; raises `PlaceListError` on a missing file or a row that does not parse)
  - `async def replace_place_list(db: AsyncSession, rows: Iterable[PlaceRow], *, source_date: date, min_rows: int = 100_000) -> int` (inserts in batches of 5,000 as it reads; raises `PlaceListError` and rolls back below `min_rows`; one transaction; returns the count)
  - `@dataclass(frozen=True) class NearestPlace: label: str; distance_km: float; far: bool`
  - `async def nearest_place(db: AsyncSession, lat: float, lon: float) -> NearestPlace | None` (None only when the table is empty)
  - `class PlaceListError(Exception)`

- [ ] **Step 1: Write the failing tests**
  - Unit: `cell_of(47.97, -122.20)` equals `cell_of(47.99, -122.21)` and differs from `cell_of(48.01, -122.20)`; `cell_of(10, 179.99)` and `cell_of(10, -180.0)` are neighbours by the ring rule (lon index 3599 and 0).
  - Unit: `list(iter_place_files(fixtures))` gives Everett with `region == "Washington"`, Paris with `region == "France"`; a directory missing `countryInfo.txt` raises `PlaceListError`; a `cities1000.txt` row with a non-numeric latitude raises `PlaceListError` (the spec: every row parses).
  - Integration: after `replace_place_list(db, rows, source_date=date(2026,12,15), min_rows=1)`:
    - `nearest_place(db, 47.98, -122.20)` → `label == "Everett, Washington"`, `far is False`
    - `nearest_place(db, 48.86, 2.35)` → `"Paris, France"`, `far is False`
    - `nearest_place(db, 47.5, -125.5)` (Pacific, ~200 km out) → a Washington town, `far is True`, `distance_km > 25`
    - `nearest_place(db, -16.8, -179.99)` → the Fiji town at 179.99 (across the antimeridian), not Apia
    - `nearest_place(db, 89.9, 0.0)` → some town, no exception
    - empty table → `None`
    - `replace_place_list(..., min_rows=100)` with the fixture rows raises `PlaceListError` and leaves the earlier rows in place
    - with `httpx.AsyncClient.send` patched to raise, `nearest_place` still answers (no HTTP in a lookup)

- [ ] **Step 2: Run them to see them fail**

Run: `cd apps/api && .venv/bin/pytest tests/unit/test_places.py tests/integration/test_places.py -q` (use the main checkout's `apps/api/.venv`)
Expected: FAIL (`app.services.places` missing)

- [ ] **Step 3: Implement** the migration, models and `places.py`.
  - Parsing: `cities1000.txt` is read from `cities1000.zip` (the member named `cities1000.txt`) when the zip is present, else from `cities1000.txt` (fixtures). Tab-separated, columns per the GeoNames readme: 0 geonameid, 1 name, 4 latitude, 5 longitude, 8 country code, 10 admin1 code, 14 population. Region: country `US` → `admin1CodesASCII` name for `US.<admin1>`; otherwise the `countryInfo.txt` country name (column 4; skip `#` lines). A row whose region cannot be found uses the country code.
  - Lookup (the ring search):

```
ri, ci = floor(lat*10), floor(lon*10)       # this photo's square
for k in 1, 2, 4, 8, 16, 32:
    cells = all (ri+dr, (ci+dc) mod 3600) with |dr|,|dc| <= k, ri+dr within [-900, 899]
    candidates = SELECT ... WHERE cell = ANY(cells)
    best = min by haversine
    if best and best.distance_km <= k * 0.1 * 111.0 * cos(radians(min(89.9, abs(lat) + k*0.1))):
        return best               # nothing outside the searched squares can be closer
fallback: the whole table, min by haversine   # far out at sea or near the poles
```

  - Ties: larger population.
  - `replace_place_list`: DELETE, then INSERT in batches of 5,000 while reading the iterator, then upsert `place_list_status` (`source_date`, `loaded_at=now()`, `row_count`, clear `last_error`), all in one transaction.

- [ ] **Step 4: Run the tests**

Run: same as Step 2, plus `.venv/bin/mypy app` and `ruff check`.
Expected: PASS; mypy clean.

- [ ] **Step 5: Commit** `feat(api): offline GeoNames town list and nearest-town lookup (row 89)`

### Task 2: Photo places get a town name

**Files:**
- Modify: `apps/api/app/services/entry_location.py` (`_choose_place(entry, db)`, `resolve_entry_location`)
- Modify: `apps/api/app/routers/v1/entries.py` (`LocationOut.far: bool = False`, set from `entry.location_far`; the PATCH that sets or clears a parent place also sets `location_far = False`)
- Modify: `apps/web/src/lib/api.ts` (`location.far: boolean`)
- Modify: `apps/web/src/components/EntryPlace.tsx`; Create: `apps/web/src/components/GeoNamesCredit.tsx`
- Test: `apps/api/tests/integration/test_entry_location.py`, `apps/web/src/components/__tests__/EntryPlace.test.tsx`

**Interfaces:**
- Consumes: Task 1's `nearest_place`, `NearestPlace`, `Entry.location_far`.
- Produces: `_choose_place(entry: Entry, db: AsyncSession) -> tuple[str | None, tuple[float, float] | None, str | None, bool]` (name, coords, source, far). `GeoNamesCredit()` component.

- [ ] **Step 1: Write the failing tests**
  - API, with the fixture list loaded: `test_photo_gps_beats_event_text` now expects `location_name == "Seattle, Washington"` and `location_far is False` (update the existing assertion `location_name is None`).
  - API: a photo 200 km out at sea → nearest Washington town, `location_far is True`; the entry's JSON `location` has `"far": true`.
  - API: empty `places` → `location_source == "photo"`, `location_name is None`.
  - API: a parent-set place with a photo attached keeps its name (existing behaviour, assert again).
  - Web: source `photo`, name "Everett, Washington", far false → text "📍 Everett, Washington (From a photo)" and a link "Place names: GeoNames".
  - Web: far true → "📍 Mill Creek, Washington (From a photo; closest location found, further than 25 km away)".
  - Web: source `photo`, name null → no `entry-place` element; sources `home` and `event` unchanged.

- [ ] **Step 2: Run them to see them fail**

Run: `cd apps/api && .venv/bin/pytest tests/integration/test_entry_location.py -q`; `cd apps/web && npx jest src/components/__tests__/EntryPlace.test.tsx`
Expected: the new and changed tests FAIL.

- [ ] **Step 3: Implement.** `resolve_entry_location` writes `location_far` alongside the name (only on change, as for the name); a non-photo source writes `False`. Remove `photo` from `UNNAMED_PLACE`'s use: a photo place with no name renders nothing. `GeoNamesCredit` mirrors `OpenMeteoCredit` (same style), shown when `source === 'photo'` and a name is present.

- [ ] **Step 4: Run** the API file, `npx jest`, `npx tsc --noEmit`, `npm run lint`.
Expected: all pass.

- [ ] **Step 5: Commit** `feat: photo places name the nearest town (row 89)`

### Task 3: Keeping the list loaded and fresh

**Files:**
- Modify: `apps/api/app/core/config.py` (`place_list_max_age_days: int = 30`, `place_list_dir: str = "/app/data/geonames"`, `place_list_url: str = "https://download.geonames.org/export/dump/"`)
- Create: `apps/api/app/workers/place_list.py`
- Modify: `apps/api/app/workers/beat_tasks.py`, `apps/api/app/workers/celery_app.py` (beat entry `refresh_place_list`, every hour)
- Modify: `apps/api/Dockerfile` (download step), `scripts/nuc/40-update.sh` (`ensure-value … PLACE_LIST_MAX_AGE_DAYS 30`)
- Test: `apps/api/tests/integration/test_place_list_refresh.py`

**Interfaces:**
- Consumes: Task 1's `iter_place_files`, `replace_place_list`, `PlaceListError`.
- Produces: `async def refresh_place_list(db_factory=db_session, *, now: datetime | None = None, transport: httpx.AsyncBaseTransport | None = None) -> str` returning one of `"loaded_shipped" | "downloaded" | "fresh" | "off" | "failed" | "busy" | "waiting"` (for tests and logs).

- [ ] **Step 1: Write the failing tests** (fixture directory as the shipped copy; an `httpx.MockTransport` serving a zip built from the fixtures for downloads; `min_rows` lowered by patching the module constant `MIN_ROWS` to 1)
  - empty table, shipped copy present → `"loaded_shipped"`; towns loaded; photo entries with no name get a location refresh queued (`refresh_entry_location.delay` called once per such entry; not for a `parent` or `event` entry).
  - empty table, no shipped copy, download OK → `"downloaded"`.
  - loaded 31 days ago, max age 30 → `"downloaded"`; status `source_date` and `loaded_at` move.
  - loaded 10 days ago → `"fresh"`, no request made.
  - `PLACE_LIST_MAX_AGE_DAYS=0` and the table loaded → `"off"`, no request; `0` and an empty table with the shipped copy → `"loaded_shipped"`.
  - download returns an HTML page (200, `text/html`) → `"failed"`; old rows kept; `last_error` says why; a second run within 24 h → `"waiting"`, no request.
  - a refresh already holding the lock → the second call returns `"busy"` (Postgres advisory lock `pg_try_advisory_xact_lock(89_001)`).

- [ ] **Step 2: Run them to see them fail**

Run: `cd apps/api && .venv/bin/pytest tests/integration/test_place_list_refresh.py -q`
Expected: FAIL (module missing)

- [ ] **Step 3: Implement.** Download with httpx (timeout 120 s, each file capped at 50 MB, streamed to a temp dir), then parse, then `replace_place_list`. After a load that changed the table, queue `queue_location_refresh` for entries with `location_source = 'photo'` and `location_name IS NULL` that are not deleted. Log `place_list_refreshed` (result, rows) or `place_list_refresh_failed` (reason), with no coordinates. Dockerfile, after `COPY . .`, as root:

```dockerfile
# Row 89: the GeoNames town list ships with the image; the worker refreshes it.
# A failed download must not fail the build: the worker downloads it later.
RUN mkdir -p /app/data/geonames && cd /app/data/geonames && \
    for f in cities1000.zip admin1CodesASCII.txt countryInfo.txt; do \
      curl -fsSL --max-time 120 -o "$f" "https://download.geonames.org/export/dump/$f" || { rm -f ./*; break; }; \
    done; true
```

- [ ] **Step 4: Run** the test file and `mypy app`.
Expected: PASS.

- [ ] **Step 5: Commit** `feat(worker): load and refresh the town list (row 89)`

### Task 4: The admin panel shows the list's age

**Files:**
- Modify: `apps/api/app/admin/cards.py` (`site_card` gains `places: PlaceListInfo | None`), `apps/api/app/admin/sources.py` (read `place_list_status`)
- Test: `apps/api/tests/unit/test_admin_cards.py`

**Interfaces:**
- Produces: `@dataclass class PlaceListInfo: row_count: int | None; loaded_at: datetime | None; last_error: str | None; last_error_at: datetime | None; max_age_days: int`

- [ ] **Step 1: Write the failing tests:** loaded 3 days ago, 130,412 towns → line ("Town list", "130,412 towns, loaded 3 days ago"), card ok. Loaded 45 days ago with max age 30 → still ok (the spec warns past twice the age). Loaded 65 days ago → warn, note with `last_error`. Never loaded → warn, "Town list not loaded yet". `max_age_days` 0 → never warns for age.
- [ ] **Step 2: Run** `cd apps/api && .venv/bin/pytest tests/unit/test_admin_cards.py -q`; Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the unit tests and the admin integration tests (`tests/integration/test_admin*.py`). Expected: PASS.
- [ ] **Step 5: Commit** `feat(admin): town list age on the Site card (row 89)`

### Task 5: Docs, full checks, ship

- [ ] **Step 1: Docs:** `design/02-data-model.md` (`places`, `place_list_status`, `entries.location_far`); `deploy/nuc-ops.md` (setting `PLACE_LIST_MAX_AGE_DAYS`, how to change it, what the admin line means); `design/08-security-privacy.md` § What goes to the AI is unchanged, but add under the place notes that photo locations are looked up on the NUC only; tracker row 89 status. Commit `docs: town names for photo places (row 89)`.
- [ ] **Step 2:** `make test-all` in the main checkout at this branch's head. Expected: "All checks passed."
- [ ] **Step 3:** Dev-stack check after it; `make migrate` shows `0036 -> 0037`; smoke 17/17.
- [ ] **Step 4:** PR; CI 12/12; merge (Andrew's standing go-ahead for rows he asked to start, 2026-12-15: confirm in the final report).
- [ ] **Step 5:** Production: database dump first, `40-update.sh` (expect `0036 -> 0037`, the image build downloading GeoNames, smoke 17/17); within the hour the worker logs `place_list_refreshed result=loaded_shipped`; the admin Site card shows the town count; existing "From a photo" entries show a town.
- [ ] **Step 6:** Andrew's check: an entry with a photo from Everett shows "📍 Everett, Washington (From a photo)" with the GeoNames credit.

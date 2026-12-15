# Name the place when it comes from a photo (tracker row 89)

Status: design approved by Andrew 2026-12-15.

## Intent

Andrew, 2026-12-06: an entry whose place came from a photo shows "📍 From a photo"; it should name the place, like "Everett, Washington (From a photo)".

Today `_choose_place` (`apps/api/app/services/entry_location.py`) keeps only the photo's coordinates, because Open-Meteo, the place search the app uses, can turn a typed name into a place but not GPS into a town. The web shows `UNNAMED_PLACE` (`apps/web/src/components/EntryPlace.tsx`).

## Goals

- A photo's GPS gives the nearest town, formatted as places are named elsewhere (`placeName` in `EntryPlace.tsx`: "Mukilteo, Washington" in the US, "Paris, France" elsewhere), then " (From a photo)".
- **No photo location ever leaves the NUC.** Core goal: a private diary of a child; where a child's photos were taken is exactly what not to send out.
- The town list refreshes itself, with how often set in a setting, not in code (Andrew: "put a cache timer on it and refresh it when the cache is stale. That cache timer can be variable so we can adjust it without code change").

## Non-goals

- Street or neighbourhood names.
- Renaming places from events or the diary's home place (they keep today's names).
- Renaming entries already named when the list later refreshes.

## Anti-goals

- A lookup service outside the house receiving photo coordinates.
- A copy of the town list held in each process's memory on a NUC that is short of memory and shared.

## Promise to families

Does not touch it, and keeps it: the lookup runs on the NUC, so photo locations stay home. The monthly download sends nothing about families.

## Approaches

### How GPS becomes a town (Andrew chose 1)

1. **Chosen: an offline town list.** GeoNames `cities1000` ("all cities with a population > 1000 or seats of adm div down to PPLA3 (ca 130.000)", GeoNames readme, read 2026-12-15), looked up on the NUC. Names towns, not streets: a park in an Everett suburb may say "Mill Creek, Washington".
2. OpenStreetMap's Nominatim online: more precise, but every photo's GPS goes out; 1 request a second; can block heavy use.
3. A paid online service (Google, Mapbox): most precise, costs per lookup, sends locations out, and Google's terms limit how results are shown and stored.

### Where the list lives (Andrew chose 1: "put the town list in the database if sql is more effifient")

1. **Chosen: a Postgres table**, read by every process, looked up by map square. One copy; replaced in one transaction, so no reader sees half a list; a few MB in the nightly backup. Each lookup takes milliseconds, and lookups are rare (when an entry's photos change).
2. A file each process loads into memory: microsecond lookups, but about 50 MB per process, several times over.

Andrew asked whether a key-value (NoSQL) store would fit. The lookup is "nearest town", not an exact key, so a key-value store needs the map-square trick below. Postgres does the same with an indexed square column, without a new service. Redis, already running as the job queue, keeps everything in memory, which is what this avoids.

## Design

### Data

- New table `places`: GeoNames id, name, latitude, longitude, country code, admin1 code, population, and `cell` (the map square: latitude and longitude floored to 0.1°, about 11 km by 8 km at Seattle's latitude; builder may choose the exact encoding), indexed.
- Region names: `admin1CodesASCII.txt` (code, name, ascii name, geonameid) for US states; `countryInfo.txt` for country names. Stored with the places or in a small companion table (builder's call).
- A row recording the loaded list's source file date, when it was loaded, the row count, and the last failed refresh with its reason.

### Lookup

- Read the photo's square and its 8 neighbours, take the nearest town by great-circle distance. Ties: the larger population. If none is found, widen ring by ring until one is: there is always an answer once the list is loaded.
- Format: US → "Name, State"; elsewhere → "Name, Country", matching `placeName`, then the source, always (Andrew, 2026-12-15: "always disclose it's from a photo even if it's closer than 25km"):
  - within 25 km: "📍 Everett, Washington (From a photo)"
  - farther than 25 km (Andrew: "Just add the further than 25km note if that matches"): "📍 Mill Creek, Washington (From a photo; closest location found, further than 25 km away)"
- **"From a photo" alone never shows** (Andrew, 2026-12-15: "I don't want from a photo to show up at all", meaning without a town). If the list is not loaded yet (a new install before its first load), the entry shows no place line until it is, then fills in.
- The API stores whether the town is farther than 25 km with the place (builder's call how), so the web can add the note.
- `_choose_place` returns the name with the coordinates for `source = "photo"`.

### Keeping the list fresh

- **A copy ships in the API image** (the three GeoNames files, about 11 MB zipped), so names work from the first start and if GeoNames is down later. When the table is empty, the app loads that copy. Claude's call: the image build downloads the files (the NUC builds its own images and has internet), so the 11 MB never enter the public Git history; if GeoNames is down at build time, the build still succeeds without the copy and the daily job loads the list once GeoNames answers. Until then, photo places show "From a photo" as today.
- **A daily background job** checks the list's age. Older than `PLACE_LIST_MAX_AGE_DAYS` (setting, default 30; `0` turns refreshing off, keeping the shipped or last copy) → download `cities1000.zip`, `admin1CodesASCII.txt` and `countryInfo.txt` from `https://download.geonames.org/export/dump/`, check it (the zip opens, every row parses, the row count is at least 100,000), and only then replace the table in one transaction. A failed download or check keeps the old list, records why, and tries again the next day.
- The download sends nothing about users: it is the same public file for everyone. GeoNames regenerates the dump daily; no rate limit for the dump files is stated (readme and export page, read 2026-12-15).
- Setting change without a code change: `sudo python3 scripts/nuc/lib/envfile.py set /etc/perfect-day/app.env PLACE_LIST_MAX_AGE_DAYS <days>`, then restart; `40-update.sh` adds the setting to existing NUCs with `envfile.py ensure`.

### Existing entries

When this ships, entries whose place came from a photo and has no name get their town filled in once.

### Credit

GeoNames is CC BY 4.0: "You should give credit to GeoNames when using data or web services with a link or another reference to GeoNames" (geonames.org/export, read 2026-12-15). Show "Place names: GeoNames" with a link next to a photo-sourced place name, as `OpenMeteoCredit` credits the weather.

### Admin panel

A line on an existing card (builder's call which): the list's age and town count; yellow when the list is older than twice `PLACE_LIST_MAX_AGE_DAYS` (refreshes failing), with the last failure's reason.

## Verify

- A photo taken in Everett gives "Everett, Washington (From a photo)" on its entry; one taken in Paris gives "Paris, France (From a photo)".
- A photo 40 km out at sea gives the nearest town with "(From a photo; closest location found, further than 25 km away)".
- No entry shows "From a photo" without a town; with the list not loaded, no place line shows.
- No request leaves the NUC during a lookup (the lookup reads only Postgres; a test asserts no HTTP client is used).
- With `PLACE_LIST_MAX_AGE_DAYS=1` and the list dated two days ago, the job downloads and replaces it; with a broken download, the old list stays and the admin line reports the failure.
- An existing "From a photo" entry gets its town after the deploy.
- Memory: API and worker memory does not grow by the list's size.

## Left to the builder

Cell encoding, the companion table for region names, bulk-load method (`COPY`), which admin card carries the line, the migration number.

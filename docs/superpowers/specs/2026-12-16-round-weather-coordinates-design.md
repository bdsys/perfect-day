# Round the coordinates sent to the weather service (tracker row 114)

Andrew approved this short design on 2026-12-16.

## Why

The weather lookup sends Open-Meteo, a third party, the entry's place as map coordinates. Those coordinates can come from a photo's GPS (`_resolve_lat_lon`, `apps/api/app/workers/enrichments.py:59`). Today they go out with 6 decimals (`apps/api/app/workers/open_meteo.py`, `fetch_daily`), about 10 cm: the exact spot where a child was. The weather doesn't need that. This serves the core goal's private diary (design/00-vision.md) at no cost to the entry.

**Promise to families:** this only sends less, so nothing new needs announcing. The public page's Open-Meteo line changes to say the coordinates are rounded. The promise is kept.

## Approaches

1. **Round to 2 decimals (about 1 km) in `fetch_daily`** (chosen). It is the only place coordinates leave for Open-Meteo, so one change covers every caller.
2. Round where the coordinates are worked out (`_resolve_lat_lon`). Rejected: the exact values are also used to compare and lock the entry's place, and future callers of `fetch_daily` would not be covered.
3. Send the town's coordinates from the offline town list (row 89). Rejected: more code, and a town's centre can be many km from where the family was, which makes the weather worse.

## What it costs (Open-Meteo docs, read 2026-12-16)

- Archive (dates two or more days back): "Best Match combines IFS HRES, ERA5 and ERA5-Land", at 9 km and coarser (<https://open-meteo.com/en/docs/historical-weather-api>). A shift of at most about 0.5 km is well inside one cell.
- Forecast (recent dates): "the highest-resolution applicable model is selected automatically", as fine as 1 to 2 km in parts of Europe and about 3 km in the US (<https://open-meteo.com/en/docs>). Near a cell edge, a rounded point can land in the next cell.
- Temperature is adjusted to the height of the requested point from a 90 m elevation model ("The elevation used for statistical downscaling. Per default, a 90 meter digital elevation model is used."). On a hillside, a shift of up to about 0.5 km can change the height used, so the temperature can differ by a fraction of a degree.
- In flat places the weather is the same; on hills or at a cell edge it can differ slightly. It is never the weather of somewhere far away.

## The design

- `fetch_daily` sends `latitude` and `longitude` with 2 decimals. Negative zero is sent as `0.00`.
- The page (`apps/web/src/lib/aiPage.ts`, "Who else gets anything?") says "the entry's place as map coordinates, rounded to about 1 km, which can come from where a photo was taken".
- `AI_TERMS_VERSION` (both copies) is the ship date in UTC. It is only recorded when someone agrees; changing it asks no one to agree again.
- design/08 records that the weather gets rounded coordinates.

## Non-goals

- Exact coordinates stored in Perfect Day and shown to the diary owner don't change.
- The place search (place names sent to Open-Meteo) doesn't change.
- Weather already fetched isn't fetched again.

## Verification

- A unit test, written first and seen failing, checks the request carries `47.61` and `-122.33` for a point at 47.6062, -122.3321, and `0.00` for -0.004.
- The page test checks for "rounded to about 1 km".
- `make test-all`, the dev-stack check, and CI. After deploy, the worker logs show weather still fetched for a new entry.

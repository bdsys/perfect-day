# Failed photo uploads: a number, a chart and an email

Andrew, 2026-12-30: "Can we create a new metric and monitor failed uploads instead so we can
track both?" and "yes" to this design. "API answers well" (deploy/grafana/slo/api-uptime.json)
does not change.

**Why.** On 2026-12-30 our own test uploads set off "API answers well", because big files take
over a second to arrive. Slow uploads stay in that target; failed ones get their own number.
Grafana's request numbers miss rare failures: the API logged 3 cut-off uploads that day
(`upload_cancelled`) and Grafana showed about 1, because `increase()` cannot see a series'
first value.

**Goal it serves** (design/00-vision.md): photos arrive without anyone minding them.

## What counts

`pd.photo.uploads` (`pd_photo_uploads_total`), one per upload try, of `POST /v1/photos` and
`POST /v1/public/{token}/photos`. Labels: `sender` (`account`, `guest`) and `outcome`.

| outcome | when | failed? |
|---|---|---|
| `stored` | 2xx, also a photo they already had | no |
| `cut_off` | 499 (the browser went away or stopped sending), 408 (guest body too slow) | yes |
| `error` | 5xx, or an error nothing handled | yes |
| `refused` | other 4xx (too big, not a photo, no room, signed out, 429), and a guest's 503 `busy` | no |

- An empty body is not a try: the app sends one after an interruption to ask whether the photo
  arrived (`findUpload`), and its usual answer is a 415.
- Every series starts at 0 in the API, so the first failure after a restart counts.

## What Andrew sees

- At a glance, beside the uptime target: "Photo uploads failed, last 24 h".
- Overview: "Photo uploads per hour, by result".
- Email only, "Photo uploads failing", people signed in: at least 6 failed tries in an hour, and
  over 20% of their tries. The app sends a cut-off photo again 5 times, so 6 is one photo that
  never got through.
- Email only, "Guest photo uploads failing": 2 or more failed guest tries in an hour, whatever the
  share (Andrew, 2026-12-30, after the finding below). Not 1: a guest who closes the page is one.

## Limits (told to Andrew)

- Tries, not photos: one that works the second time still adds one failure.
- Uploads that never reach the NUC (525s, row 153) are not seen.
- Profile pictures and Google Photos imports are not counted.
- The guest page never sends a cut-off photo again (`GuestPhotoUpload.tsx` retries only `busy`), so
  each failure can be a lost photo. Found while building; tracker row 163.

## Promise to families

Counts only: no person, diary, photo, size or address. The `/ai` page already says Grafana gets
"how long our server took to answer each page and finish each job, and whether it worked", so it
does not change. Nothing new to turn off.

## Approaches

1. **Count in the API (picked):** sees every try that reaches us, starts at 0, no new data.
2. Grafana's existing request numbers: no code, but the first failure after each restart is lost.
3. The browser reports failures: would also see 525s, but is more work and new data from
   families' browsers. Left out for now.

# Grafana dashboards, alerts and outside checks (row 81)

Everything here is applied to the Grafana Cloud stack by `scripts/grafana/apply.py` (below).
The NUC's collector sends the data (`deploy/nuc-ops.md` § B-Telemetry). Design of the alerts
and the front page: `docs/superpowers/specs/2026-12-23-row-81-alerts-and-apm-design.md`.

| File | Shows |
|---|---|
| `at-a-glance.json` | **The front page.** Website, API and NUC up or down; server errors, requests and the slowest page in the last 24 hours; outside-check time against its usual; the slowest routes (click one for its slowest requests) and the slowest requests (open one for where the time went); NUC memory and processor. |
| `overview.json` | Requests per minute, error rate, p50 and p95 by route, time spent in the database, Redis, photo storage (Garage) and outgoing calls (httpx, by host). |
| `components.json` | PostgreSQL, Redis, Garage, Caddy, CrowdSec, the NUC (memory, swap, processor, disk) and each app's own memory and processor time. |
| `tasks.json` | Celery task duration and failures, by task name. |

**Check the panel queries against real data in production check C2.** Grafana had no data
when these were written: the metric names are derived from what the code emits, as Grafana
Cloud's OTLP endpoint stores them (dots to underscores, `_seconds`, `_total`, `_bucket`),
and the Garage, Caddy, PostgreSQL, Redis and host names are the exporters' documented ones.
Fix any panel that stays empty once its source has been sending for a few minutes.

## Import

1. In Grafana Cloud: **Dashboards → New → Import → Upload dashboard JSON file**.
2. Pick one of the files above. The data sources are already named in the file
   (`grafanacloud-prom` for metrics, `grafanacloud-traces` for traces), so there is nothing
   to map. Import each file once.
3. Importing a file again with the same `uid` replaces that dashboard (after a fix here).

Imported 2026-12-22 by Claude through Grafana's API (`POST /api/dashboards/db`, `overwrite: true`) with the admin service-account key Andrew allowed for this; the Grafana connector itself runs with writes off. Re-import the same way after a fix, or by hand as above.

**Empty is not always broken.** "Error rate (5xx)" and "S3 errors per second" read 0 until the first error (Garage creates its error counter only then). The outgoing-call panels stay empty until the apps first call Google, Open-Meteo, an AI provider or Resend, and "Failed runs per minute" until a task fails.

## Where the "time by dependency" numbers come from

The overview's dependency panels, and the failed-tasks panel, query **traces** in the Tempo
data source (`grafanacloud-traces`) with TraceQL metrics (`quantile_over_time(duration, …)`,
`rate()`). The apps send one span per database, Redis, S3 and outgoing call, but no metric
for them, and the dashboards don't depend on Grafana's span metrics (switched on since; they feed
Application Observability). Traces are kept 14 days on the free plan; these panels
cannot look further back than that. The average outgoing-call time by host is also there
from metrics (also kept 14 days on the free plan).

Nothing here filters or groups by a person, a diary or a client: the apps never send
those (`apps/api/tests/unit/test_grafana_dashboards.py` checks the queries).

## Apply everything: `scripts/grafana/apply.py`

```
GRAFANA_URL=https://<stack>.grafana.net GRAFANA_ADMIN_TOKEN=<admin service-account key> \
ALERT_EMAIL='<address>[;<address>]' python3 scripts/grafana/apply.py [--dry-run] [what ...]
```

`what` is any of `dashboards mute-timings contact-points policy rules slo checks` (default all).
Every object has a fixed uid or name, so running it again changes things in place. It never
prints the key or the addresses. Without `ALERT_EMAIL` it emails the stack's one human Admin
user. Grafana Cloud only emails members of the organization: invite an address as a Viewer
before adding it (found 2026-12-23).

| File | What |
|---|---|
| `alerting/rules.json` | Our rules, group `perfect-day`, folder Perfect Day (below). |
| `alerting/contact-points.json` | `pd-email` (email) and `pd-text` (Grafana IRM, which texts). Addresses and the IRM link are filled in at apply time. |
| `alerting/policy.json` | Our three routes. The stack's root route (receiver `empty`, which Grafana's own Knowledge-graph rules use) and any other route are kept. |
| `alerting/mute-timings.json` | `night`: 21:00 to 09:00 `America/Los_Angeles`, on the text route only. |
| `synthetic/checks.json` | The two outside checks. |
| `slo/*.json` | The uptime target (row 135), sent to the SLO plugin and matched by name. |

The contact-points step also makes, once, the IRM side: integration "Perfect Day alerts",
escalation chain "Perfect Day: text Andrew", and Andrew's IRM steps "text me" (normal and
important). IRM texts nobody if a person has no steps; the first test on 2026-12-23 found
that. Andrew's phone number is his own IRM setting, never here.

## The alerts (applied 2026-12-23)

| Alert | When | Who hears |
|---|---|---|
| Website down | every outside check of `https://perfectday.andrewlass.com/` failing for 5 minutes | email and text |
| API down | every outside check of the API's `/readyz` failing for 5 minutes: no answer, a 503 (database or Redis down), or an answer without `"storage":"ok"` (photos unreachable) | email and text |
| Site slow | outside-check time, 15-minute average, over 3 times its 7-day median and over 1 second, for 5 minutes | email |
| API errors | over 5% of API requests in 15 minutes end in a 5xx, with at least 20 requests | email |
| NUC silent | no host numbers from the NUC's collector for 10 minutes | email |
| NUC disk filling | a NUC disk more than 85% full for 15 minutes | email |
| NUC memory low | under 500 MB of memory available for 15 minutes | email |
| NUC running hot | processor over 90 °C for 10 minutes (it throttles at 100 °C) | email |
| NUC restarted | the NUC started less than 20 minutes ago (a watchdog reboot, or by hand) | email |
| Backup problem | the last nightly backup not ok, or the newest NAS copy over 26 hours old | email |
| Deploy failed | the last `40-update.sh` run did not finish; clears with the next good deploy | email |
| Background work stopped | the 5-minute "diaries due a scan" task has not finished once in 30 minutes: worker, beat or Redis stopped | email |
| Real visitor check failing | signing in, opening the diary and the entry and seeing its photo has failed from both places for 35 minutes (row 135) | email |
| AI failing | at least 3 AI calls in the last hour, and more than half did not answer usably (row 135) | email |
| Photo uploads failing | people signed in: at least 6 photo upload tries in the last hour were cut off or hit an error of ours, and that is over 20% of their tries | email |
| Guest photo uploads failing | guests on a photo link: 2 or more tries in the last hour were cut off or hit an error of ours, whatever the share, because the guest page does not send them again | email |
| Web firewall down | CrowdSec's numbers unreachable for 10 minutes; pages still load, unchecked (row 161) | email |
| Web firewall rules are old | the daily rules update failed, or has not worked for 7 days | email |
| New web firewall rule set | a newer OWASP rule set is out; it needs a tested release | email |
| Many suspicious requests | CrowdSec matched over 100 requests in an hour | email |
| Web firewall slow | CrowdSec's check averages over 100 ms for 15 minutes | email |
| Uptime target burning fast | the SLO plugin's fast-burn rule for "API answers well": at this rate the 14-day allowance is gone in about a day; at least 10 bad requests | email and text |
| Uptime target burning slowly | the SLO plugin's slow-burn rule: the allowance is going faster than it should over hours; at least 10 bad requests | email |

The last seven (row 134, 2026-12-23) watch the NUC failing slowly, before the site goes
down. Backup and deploy results reach Grafana through
`/var/log/perfect-day/metrics/perfect-day.prom`, which `scripts/nuc/lib/status.sh` rewrites
on every status write: numbers only (results and times), world-readable so the
unprivileged collector can read it; the status files themselves stay root-only.

- **Texts never between 21:00 and 09:00 Pacific**; email at any hour. A "down" still firing
  at 09:00 should text then (Grafana's Alertmanager sends a still-firing alert at the next
  group interval, 5 minutes, once the mute ends). Expected, not yet seen live.
- Recovery ("resolved") goes by email only.
- No data: the down, NUC-silent and backup rules treat missing data as trouble; slow,
  errors and the other NUC rules treat it as a quiet night ("NUC silent" covers no host
  numbers at all).
- Tested 2026-12-23: a test email reached `pd-email`; a temporary always-firing "down" rule
  reached IRM and texted Andrew. The test rule was deleted.

## AI numbers (row 135)

Every AI provider call, retries and failures included, goes through `AiMeter`
(`apps/api/app/services/ai_meter.py`), which also records it for Grafana
(`app/services/ai_metrics.py`, meter `perfectday.ai`):

| Series | What | Labels |
|---|---|---|
| `pd_ai_calls_total` | calls | provider, model, outcome, kind |
| `pd_ai_call_duration_seconds` | how long each took (buckets 1 to 120 s) | provider, model, outcome, kind |
| `pd_ai_tokens_total` | tokens billed | provider, model, kind, direction (`in`, `out`, `cache_write`, `cache_read`) |
| `pd_ai_cost_usd_total` | cost, when known | provider, model, kind |

- outcome: `answered` (the provider sent a full reply; our JSON and fact checks may still
  reject it, so it does not mean the draft was good), `unusable` (answered but cut off or declined), `error` (the provider
  said no), `abandoned` (we stopped waiting; cost not known, so none is recorded). kind:
  `draft` (the worker) or `rule_suggestions` (the API).
- `model` is the configured model, not the name the reply gives back, so a dated version never
  makes new series. The `ai_calls` table keeps the exact name.
- Only those labels get through (a View, and `ALLOWED_AI_METRIC_ATTRIBUTES`): never a prompt,
  a reply, a diary, an entry or a person (`apps/api/tests/unit/test_ai_metrics.py`).
- Each process starts its call, token and cost series at 0 when telemetry starts (the
  worker's children: drafts; the API: rule suggestions), because `increase()` cannot see a
  series' first value and AI calls are rare. Until 2026-12-27 only the calls were, so the
  first draft after a deploy read as 0 tokens and $0. The time histogram can't be started
  without a made-up call, so the p95 tile misses the first call after each restart.
- Money is exact on the admin panel's AI costs page. Overview's AI row is for speed and
  failures.

## Photo uploads (2026-12-30)

`pd_photo_uploads_total` counts every try to upload a photo, by people signed in and by guests
on a photo link (`apps/api/app/middleware/upload_count.py`). Labels: `sender` (`account`,
`guest`) and `outcome`:

- `stored`: saved, or already in their library.
- `cut_off`: the photo stopped coming (a locked phone, a lost connection, a stall), or a guest's
  took over 5 minutes. For people signed in, the app sends it again by itself, up to 5 times. The
  guest page does not: that photo is lost unless the guest picks it again.
- `error`: a 5xx, our own fault.
- `refused`: too big, not a photo, no room, signed out, too many at once (a guest's 503 `busy`
  too). Never part of "failed".

"Failed" is `cut_off` and `error`. At a glance shows it beside the uptime target, and Overview's
Photo uploads row shows all four. Good to know:

- It counts tries, not photos: one that arrives the second time still adds one failure.
- An upload that never reaches the NUC (a 525, row 153) is not seen.
- The app's "did that photo arrive?" after an interruption has no photo in it and is not counted.
- Every series starts at 0 when the API starts, so the first failure counts.
- "API answers well" below still counts slow uploads as slow (Andrew, 2026-12-30: keep it, and
  track both). Silence it before a test that uploads many big photos.

## Uptime target (row 135)

`slo/api-uptime.json`, "API answers well": **99.5% of API requests answer without a server
error and in under 1 second, over 14 days.** Health checks (`/readyz`, `/healthz`) and browser
preflights (`OPTIONS`) don't count. It reads the request-time numbers the API already sends
(`http_server_request_duration_seconds`, its 1 s bucket). 0.5% of 14 days is about 1.7 hours of
bad time.
- **14 days, not 28:** the free plan keeps metrics 14 days (grafana.com/pricing, read
  2026-12-24), so a 28-day number would only ever see 14. On a paid plan (13 months), change
  `window` to `28d` and the tiles' `[14d]` with it.

- `apply.py slo` sends it to the Grafana SLO plugin (Alerts & IRM, SLO). The plugin makes its
  own recording rules and its two burn-rate rules, with our `notify` labels, so they follow
  our routes. A rerun updates the same SLO: it is matched by name, and two with our name
  stop the apply.
- Both rules wait for at least 10 bad requests (`minFailures`): with about 170 requests an
  hour, 2 slow photos in a quiet hour would otherwise text Andrew.
- At a glance, row "Uptime target": the 14-day share and the allowance left, from the same
  numbers the SLO counts (a test keeps them the same).
- It started red (2026-12-24): before #289 (photo queue) many photos took over 1 s, and those
  days stay in the 14-day window until about 2027-01-07.
- Most API requests today come from the real-visitor check (8 runs an hour, about 20 requests
  each), so until families use it more, the number mostly measures that check.

## Deploy marks (2026-12-23)

Every chart on the four dashboards draws a line across the time of each deploy (Andrew: "so
that it's obvious when a deploy to prod may have caused a change"). Hover one for the commit
and the pull request's title.

| Colour | Layer (dashboard settings, Annotations) | Tags |
|---|---|---|
| blue | Deploys | `perfect-day` and `deploy` |
| orange | Rollbacks | `perfect-day` and `rollback` |
| red | Failed deploys and rollbacks | `deploy-failed` or `rollback-failed` |

- **Where they come from.** `40-update.sh` and `50-rollback.sh` post one organization
  annotation at their end (`scripts/nuc/lib/deploy-mark.sh`), from the migrations step (a
  rollback: its restart) to the end of the smoke test. A deploy that fails before migrations
  changed nothing in production and leaves no mark. A mark is never a reason for a deploy to
  fail: no settings file, Grafana down or a refusal all print one line and carry on.
- **The key.** `/etc/perfect-day/grafana-deploy-mark.env` on the NUC (root, 600) holds
  `GRAFANA_URL` and `GRAFANA_MARK_TOKEN`, a key of the service account `pd-nuc-deploy-marks`.
  That account has no basic role and only `fixed:annotations:writer`: create, change and delete
  organization annotations. Checked 2026-12-23: it is refused dashboards, alert rules and even
  reading annotations. Make or replace the key (older keys are deleted):
  `python3 scripts/grafana/apply.py deploy-marker | ssh-nuc 'sudo install -m 600 -o root -g root /dev/stdin /etc/perfect-day/grafana-deploy-mark.env'`.
  The command refuses to print to a terminal.
- **Back-filled.** The 9 deploys from 2026-12-22 16:00 UTC (when performance data began) to
  2026-12-23 19:00 were added from the NUC's deploy logs; their text says so, and they span the
  whole deploy, not only the restart.
- **Sent to Grafana:** commit ids, commit or pull-request titles and times. Never anything of a
  family's.

## Outside checks (Synthetic Monitoring)

Two HTTP checks every 2 minutes from Oregon and Northern Virginia (Andrew: one probe each
coast): the home page and the API's `/readyz`, expecting 200 (and, for `/readyz`, `"storage":"ok"` in the body: it answers 200 with storage down). 2 checks x 2 probes x 21,600
= 86,400 executions a month; the free tier has 100,000, and `apply.py` refuses a change
that goes over. `basicMetricsOnly` keeps their series few. The check time is
`probe_duration_seconds`; success is `probe_success` (labels `job` = website or api, `probe`).

### Real-visitor check (row 135, browser)

`deploy/grafana/synthetic/real-visitor.js`, the check `real-visitor` in `checks.json`: every
15 minutes from Oregon and Northern Virginia, a k6 browser signs in as
`real-visitor-check@example.com`, opens the diary "Synthetic check" and the entry "Synthetic
check entry", and waits for its photo; slower than 30 s counts as a failure. 2 probes x
2,880 = 5,760 browser runs a month, against a separate free allowance of 10,000, which
`apply.py` also checks. Results: `probe_success{job="real-visitor"}` and
`probe_duration_seconds`; page timings `probe_browser_web_vital_lcp`, `_ttfb` and the rest,
by `url` (the test account's diary and entry ids are in it: made-up data).

The account is free tier, made up, never connected to Google (so it never scans or reaches
the AI), with every email off. Its password is the Synthetic Monitoring secret
`pd-real-visitor-password` and `/etc/perfect-day/real-visitor.password` on the NUC (root,
600), never in the repo. Set it, or set it again: `deploy/nuc-ops.md` § Real-visitor check.
Its alert treats no data as fine: a failed run still reports `probe_success` 0, so no data
means no run yet (a new check would otherwise alert before its first run). Each run signs
out at the end, best effort, so its session ends then; a failed sign-out is in the run's
log and does not fail the run.

Run it against the dev stack (with the account made and seeded there first):

```bash
docker run --rm --network host -v "$PWD/deploy/grafana/synthetic:/s" \
  grafana/k6:latest-with-browser run -e BASE=http://localhost:3000 \
  --secret-source=mock=pd-real-visitor-password=<dev password> /s/real-visitor.js
```

## Application Observability

Grafana's own APM screens: menu **Observability → Application** (api, web, worker). It
counts hosts by `grafana.host.id`, which the collector sets to `pd-nuc-1` since 2026-12-23:
one host, about 744 host hours a month against the free tier's 2,232.

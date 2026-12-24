# Row 135: telemetry, the free next steps (design)

Andrew, 2026-12-23: "Yeah sure let's do all of these." The six items in tracker row 135,
with "Be sure to include dashboard updates with these new metrics", and "Not willing to pay
for anything yet". Builds on row 81 (`design/observability.md`) and row 134 (NUC health alerts).

## Why

The core goal ([`design/00-vision.md`](../../../design/00-vision.md)) is a diary that "just
works" for a busy parent, with his wife and mom able to look at any time. Today we know when
the site is *down*. We don't know when signing in, a diary or a photo is broken while the
home page still loads, or *why* a slow page is slow below the database. These six close
those gaps, so we hear about a problem before the family does.

**Goals.**
- Know within 30 minutes when a family member can't sign in, open a diary or see a photo.
- See where time goes inside the API and worker, down to the function.
- One "are we meeting our promise" number, with an alert when it's slipping.
- See the AI's speed, failures and fallbacks next to everything else.
- See errors that happen at Cloudflare, before the NUC.
- Know roughly how many people at once the NUC can serve.
- Every new number has a panel on a dashboard Andrew already uses (his request).

**Non-goals.** Paid features (row 136). Real-visitor browser monitoring (Faro, ruled out for
privacy in row 81). New alert channels: alerts reuse the existing email and texting routes.

**Anti-goals.**
- Anything that sends a family's words, photos, names, emails or addresses to Grafana or
  Cloudflare. Profiles hold function names only. AI numbers hold counts and timings, never
  prompts or replies. Cloudflare numbers hold counts by status, never addresses or paths.
- Anything Claude can't read through its connectors (feedback rule).
- An alert that fires on a healthy system (the 12-23 backup lesson). Every new rule gets the
  test `test_rules_that_alert_on_no_data_return_a_number_when_all_is_well` already enforces.
- Going over a free allowance without noticing.

**Promise to families.** Not touched. Nothing new about a family leaves the home network. The
test account holds made-up data only and never connects Google or reaches the AI.

## Free allowances (Grafana Cloud free plan, checked 2026-12-23)

| Item | Allowance | Today | This adds | After |
|---|---|---|---|---|
| Metric series | 10,000 | 4,435 active | ~700 (browser ~150, AI ~300, SLO ~25, Cloudflare ~20, profiles 0) | ~5,100 |
| Browser check runs | 10,000/month | 0 | 2 places × every 15 min = 5,952 | 5,952 |
| API check runs | 100,000/month | ~89,000 | 0 (unchanged) | ~89,000 |
| Profiles | 50 GB/month | 0 | estimate 2–6 GB (measured on day 1) | |
| k6 cloud | 500 VU-hours | 0 | 0 (runs on the laptop) | 0 |

The trial ends about 2027-01-04. Everything here is within the Free plan, not only the trial.

## Order and shape

Six pull requests, one per item, in this order. Each includes its own dashboard panels, tests,
runbook lines, and the full test and dev-stack checks before merge. Grafana objects (checks,
dashboards, rules, SLO) stay in the repo and go out through `scripts/grafana/apply.py`, as
today.

### 1. "Real visitor" browser check

**What.** A Grafana Synthetic Monitoring k6 *browser* check, every 15 minutes from Oregon and
Northern Virginia. It signs in as a test account, opens its diary, opens an entry, and waits
for the entry's photo to appear. Any step failing, or the whole run taking over 30 s, counts
as a failure.

**Test account.** `admin.sh users create` on the NUC, free tier, address
`real-visitor-check@example.com` (a reserved domain that can never receive mail, like the
smoke test's accounts, and not matched by `purge-smoke`). Its password is generated, sent to
the NUC and to the check's Synthetic Monitoring secret without being printed or written to
the repo, and kept on the NUC in a root-only file so it can be set again. One diary named
"Synthetic check", no Google connection (so it never scans and never reaches the AI), every
email and phone notice off. One manual entry with one generated picture (shapes, no people).
I create these once through the API as that account.

**Alert.** "Real visitor check failing": fails on both probes for 2 runs in a row (about 30
minutes), email only. Low-noise by design: one probe's blip,
like the handshake failures from Virginia, doesn't fire it.

**Dashboard.** At a glance: a "Sign-in to photo" row with pass/fail per place and the run's
total time. Overview: the browser's page-load times from the check (largest paint, time to
first byte).

**Things to handle.**
- The sign-in limit is 10 a minute per address; this is 2 every 15 minutes. Fine.
- Each sign-in stores a session row that today is never deleted (no cleanup of expired
  sessions). The check signs out at the end, and I'll add a nightly cleanup of sessions
  expired more than 7 days ago. That helps every account, not just this one. *My call.*
- The admin panel's People count goes up by one. I'll leave that as it is rather than add a
  "test account" flag. *My call.*
- `purge-smoke` only removes `smoke+<digits>@example.com`, so it can't delete this account.

### 2. Profiling (Pyroscope)

**What.** The `pyroscope-io` Python package (2.0.1, supports our Python 3.12) inside the API
and the worker. It samples which functions are running, about 100 times a second. It sends to
the collector on the NUC (`pyroscope.receive_http`), which forwards to Grafana
(`pyroscope.write`), so the key stays in the collector as it does for everything else.

**Worker.** The worker forks 2 child processes. Profiling starts in each child after the fork
(the same hook telemetry already uses), never in the parent.

**Cost check.** Measured for a day after deploy: memory and CPU of the API and worker
containers before and after. If either grows by more than 5%, profiling turns off with one
setting (`PROFILING_ENABLED`, off in dev) and I report back.

**Privacy.** A profile is function names and file paths with times. No arguments, no values.
Labels are only service, version and host, never a user or diary.

**Needs from Andrew.** One step: add the "profiles:write" permission to the existing Grafana
Cloud access policy the NUC uses. I'll send the exact clicks. I can't do it myself: access
policies live on grafana.com, outside the stack my key reaches.

**Dashboard.** Components: an "Where the API spends its time" flame-graph panel and the same
for the worker. Traces link to profiles for the same moment (Grafana's built-in
traces-to-profiles).

### 3. Uptime target (Grafana SLO)

**What.** One target: **99.5% of API requests answer without a server error and in under
1 second, over 28 days.** Health checks (`/readyz`, `/healthz`) don't count. Built from the
request-time numbers we already collect (`http_server_request_duration_seconds`, its 1 s
bucket). 99.5% over 28 days allows about 3.4 hours of bad time. *My call on both numbers.* We
currently meet it, so it starts green, and I'll tighten it once we have a month of data.

**Alerts.** The SLO's built-in "budget burning fast" (texts and email, the same quiet hours)
and "budget burning slowly" (email only). Both carry our routing labels, so they follow the
existing rules.

**Dashboard.** At a glance: "Uptime target" (this month's %, budget left). The SLO plugin also
makes its own dashboard; I'll link to it.

### 4. AI call numbers

**What.** Every AI call already passes through one place that records its cost
(`AiMeter`). It will also record OpenTelemetry numbers:
- `pd_ai_calls_total`: calls, by provider, model, outcome (answered / unusable / error /
  abandoned) and kind (draft / rule suggestion).
- `pd_ai_call_duration_seconds`: how long each call took, with buckets 1–120 s.
- `pd_ai_tokens_total`: tokens, by provider, model, and direction (in / out / cache).
- `pd_ai_cost_usd_total`: cost, by provider and model.

Only those labels are allowed (through the same allowlist the rest of the app uses). No
prompt, reply, diary, entry or user id is ever attached, and a test proves it.

**Dashboard.** A new "AI" row on Overview: calls per hour by outcome, p95 time, how often it
fell back to Gemini, tokens and cost per day. The admin panel's AI costs page stays the place
for money, and this is for speed and failures.

**Alert.** "AI failing": more than half of calls in the last hour failed, with at least 3
calls. Email only.

### 5. Errors at Cloudflare

Row 135 said "I check it when an alert fires". Andrew asked for dashboards, so I propose a
small step up that's still free:

**What.** A timer on the NUC, every 5 minutes, asks Cloudflare's analytics for the last
10 minutes and writes counts to the file the collector already reads (as backups do). Counts
of **visitor** requests only (`requestSource: eyeball`, so Early Hints lookups never count),
per site (web, API), grouped as OK / 4xx / 5xx, plus the handshake-failure (525) and timeout
(522, 524) counts on their own. No addresses, paths or countries.

**Needs from Andrew.** A Cloudflare API token that can only *read analytics* for
andrewlass.com. I'll send the exact clicks. It's stored on the NUC in a root-only file, like
the Grafana key.

**Dashboard.** At a glance: "Errors at Cloudflare" (5xx per hour, handshake failures marked).
**Alert.** "Cloudflare can't reach the NUC": more than 5% of visitor requests failed at
Cloudflare over 30 minutes, with at least 20 requests. Email only.

*Alternative considered:* Grafana's "Infinity" plugin querying Cloudflare directly from
Grafana. It's free too, but it puts the Cloudflare token in Grafana and its alerts are less
dependable. Rejected.

### 6. Load test (k6)

**What.** A k6 script in the repo (`scripts/load/`), run with the `grafana/k6` container
against the **dev stack on the laptop**, never the NUC. It simulates people signing in,
opening the feed and a diary, and loading photos, from 1 to 30 at once over 10 minutes. It
records where it slows down (p95 over 1 s) and where errors start.

**Result.** A short write-up in `docs/` with the numbers and the caveat that the laptop isn't
the NUC, so it's a rough ceiling. **No dashboard:** it's a one-off run on the laptop, not a
live number. This is the one item without panels, and I'll say so in the write-up.

## Verification (each item, after deploy)

- **1:** Both probes pass for an hour. A deliberate failure (the check's password changed)
  fires the alert by email, and putting it back resolves it. No email is sent to the test
  address (the admin panel's Email card).
- **2:** Flame graphs appear for the API and the worker's children. The day-1 memory and CPU
  comparison is posted.
- **3:** The SLO shows in Grafana with a sensible percentage, and its alert rules carry our
  routing labels.
- **4:** A real draft shows up as one call in `pd_ai_calls_total`, with the same tokens as
  its `ai_calls` row. A test proves no other labels get through.
- **5:** Panel counts match a direct Cloudflare query for the same hour, within sampling.
- **6:** The write-up exists, with the command to rerun it.
- **All:** the series count stays under 6,000, browser runs track 5,952 a month, and the
  dashboards load.

## Left to the builder

Exact panel layout, the k6 script's steps and pacing, bucket edges beyond those named, and the
timer's retry and backoff. Everything else is decided
above.

# Row 120: Logs refresh choices, a next-refresh bar, errors over 24 hours

Short design (a small change). Tracker row 120 (Andrew, 2026-12-17, after validating
row 117).

## Why

Andrew reads the admin panel now and then, not every hour, and often on his phone. Today:

- The Logs page refreshes every 10 seconds, fixed (`EVERY_MS` in
  `apps/api/app/admin/static/logs.js`), and nothing shows when the next refresh is due.
- The home page's Needs attention counts errors and criticals over the **last hour** only
  (`error_count(engine, timedelta(hours=1), …)` in `apps/api/app/admin/pages.py`;
  "N errors in the last hour", linking `/logs?since=1h`, in
  `apps/api/app/admin/health_watch.py`). An error from three hours ago has gone from the
  home page by the time he looks.

Vision (`design/00-vision.md`): admin-only. It serves the operator side of a diary that
runs by itself: Andrew sees what went wrong since he last looked, without watching.
**Promise to families: not touched** (no family data, nothing new leaves the NUC).

## What

1. **How often the Logs page refreshes:** 10 s, 30 s, 1 min or 5 min, in a small
   **Every** choice beside Pause. Default 10 s (as today).
2. **When the next refresh is due:** a thin bar beside it fills from empty to full over
   the chosen time, then the page refreshes and the bar starts again:

   ```
   [Pause]  Every [30 s ▾]  ▓▓▓▓▓▓▓░░░░░░  Refreshing every 30 seconds.
   ```

3. **Home page: errors and criticals over the last 24 hours**, coloured by how fresh the
   newest is (**Andrew chose (b)**, 2026-12-18: "Yeah I like B"):

   ```
   3 errors in the last 24 hours (newest 4 h ago)      ← amber: newest over an hour old
   1 error in the last 24 hours (newest 12 min ago)    ← red: newest within the hour
   ```

   Red only when the newest counted line is under 1 hour old; amber otherwise. It links to
   the Logs page's last 24 hours of criticals and errors, with **Hide known** on, so the
   page shows the lines the count counted. A "Don't count" rule (row 117)
   still keeps matching lines out of the count and out of "newest".

## Decisions (mine unless marked)

- **The choice is remembered in that browser** (`localStorage`, key
  `pd-admin-logs-every`), so it survives a reload and a later visit; phone and laptop can
  differ. A missing or unknown stored value means 10 s. Not on the account: it's a viewing
  preference for one screen, and the account column would need a migration for little gain.
- **Pause or an open Details panel stops the bar** (it empties) and the status says why:
  "Paused." / "Paused while Details is open." Today the refresh already skips in both cases;
  now it shows. On Resume or closing Details the page refreshes at once and the bar starts
  again from empty: you've been away from the newest lines.
- **The bar counts real time** (added after the review): a phone asleep or a background tab
  runs no timers, so when the page is shown again a refresh that is due happens at once. A
  request that hasn't answered in 30 s is given up and the status says it couldn't refresh.
- **Changing the choice** restarts the bar from empty with the new time; no refresh at that
  moment.
- **The bar is a native `<progress>`** updated once a second by `logs.js`: no inline style,
  so the strict Content-Security-Policy (`default-src 'self'`) stays as it is; coloured with
  the row 118 variables (`--accent`, `--border`) so it follows light and dark. With 10 s it
  moves in 10 steps, which is enough.
- **Status and error texts follow the choice:** "Refreshing every 5 minutes.",
  "Couldn't refresh; trying again in 30 seconds."
- **The Every choice only shows when the page refreshes** (newest page, logs collected),
  like Pause today.
- **"newest X ago"** uses the same wording as Needs attention's "since" times
  (`12 min`, `4 h`).
- **The count stays the only thing the home page asks the logs database** (one query for
  count and newest time together), so the home page costs the same.

## Approaches considered

- **Remember the choice:** in the browser (chosen); on the account like the theme (needs a
  migration, and the same choice would apply on phone and laptop); in the page address
  (lost when you come from the home page link). Not remembered at all was ruled out: the
  row asks to choose, and a choice that resets each visit is barely one.
- **24 hours:** always red (as first asked; red stops meaning "look now", and one error keeps
  the home page red for a day) vs coloured by age (**chosen by Andrew**).
- **Indicator:** a bar (chosen) vs a circle: a circle needs SVG drawn by the script; a
  native progress bar needs nothing new and reads at a glance on a phone.

## Non-goals

- Any other change to the Logs page or home page layout (Andrew's Claude Design pass).
- Refresh choices longer than 5 minutes, or "off" (Pause already does that).
- Changing which severities count (critical and error, as today).

## Checks

- Each interval refreshes on time, and the bar matches it (jsdom test with fake time, in
  `scripts/tests/admin-logs-js.test.sh`).
- The choice survives a reload; an unknown stored value falls back to 10 s.
- Pause and an open Details stop the bar and say so; Resume and Close refresh at once.
- An error 3 hours old shows on Needs attention, amber, "newest 3 h ago", linking to the
  Logs page's last 24 hours; one 20 minutes old makes it red; one 25 hours old doesn't
  count; a "Don't count" rule still keeps a matching line out of the count and the newest.
- The page's Content-Security-Policy is unchanged; the bar reads in light and dark.

# Backlog, release 2: updates that can't be skipped unseen (row 172)

**Status:** approved by Andrew, 2026-12-31. Not built yet. The push, the full local run, the merge, the deploy and making the check required each wait for his yes.

**Why:** Andrew wants every Claude agent to keep the backlog current (2026-12-31). Release 1 (row 171) relies on written instructions and a reminder at session start. The page flags an item whose pull request was merged after its last update, but only if the title names the row. Of the 299 pull requests merged since 2026-11-17, not counting automatic ones, 94 named none. Andrew approved the three parts below the same day.

**The goal it serves:** none of it is visible to families, and no family data is touched. It keeps work on the diary from being forgotten.

## 1. Every pull request names its row

A new GitHub check, **Row in title**, required before anything merges into `main`.

| Title | Result |
|---|---|
| names a row that exists, like "(row 172)" or "(rows 35, 129)" | passes |
| says "(no row)" | passes, and the Backlog page lists it |
| opened by GitHub's update robot, Dependabot | passes; row 58 covers those updates |
| names a row that isn't in the backlog | fails, and names the row |
| names nothing | fails, and says what to add |

- A workflow of its own, so correcting a title reruns only this check (seconds), not the whole CI.
- The title is untrusted text: it reaches the script as an environment variable, never as part of a command.
- It fetches the `backlog` branch to see which rows exist. If that fails it fails too, and a rerun fixes it.
- It reads titles with the code the page uses, so both always agree. That code learns "rows 156 to 158", "rows 156-158", "rows 171/172", "rows 35 & 129" and "row #160", and stops reading "(row 63, 2 fixes)" as rows 63 and 2 (left open in #383).
- **Order:** merge the check first, see it pass, then make it required. The two open Dependabot pull requests (#343, #150) need one rerun after that.

## 2. A deploy flags what it put live

`40-update.sh` already writes the running commit, the time and the result to `deploy-status.json`, which the panel reads. `50-rollback.sh` will add the commit it went back to. After a failed deploy the page says it can't tell what is live. GitHub's list of merged pull requests, which the panel already fetches, says which one made that commit; that one and every earlier one are live.

An item is flagged "#381 went live after the last update" when all of these hold:
- its state is idea, ready, design, building or waiting
- a live pull request names it, in the title or in the item's `prs`
- that pull request first went live after the item's last update. The panel remembers when each one did; comparing with the newest deploy alone would flag old work again at every deploy (found while planning)

Any update clears it, so a row with several steps isn't flagged for ever. The panel keeps its own list of every pull request merged in the last 90 days: GitHub's list shows the last 100 *touched*, and a tidy-up of old branches pushed 15 of the 20 newest out of it (found in review). If the running commit isn't in that list, the page says that this can't be checked. The start-up step can't see the NUC, so this flag is on the page only.

## 3. Nothing sits forgotten

Items on ready, design, waiting or live are flagged after 30 days without an update. Ideas are not. An item whose due date is still ahead isn't either: somebody already decided when to look.

All items got the same date in the move, so about 30 would come up together on 2027-01-30. The page therefore gathers them in one folded line, "Not touched for 30 days (29)", oldest first, and the start-up step shows only the five oldest. `backlog.py set 160 --note "Still right."` clears one.

## Not in it
- **Checking that an item was really updated before the merge.** The check would have to wait for an update that needs the pull request's number first. Parts 1 and 2 make a skipped update visible instead.
- **Checking that what an agent wrote is true.** Nothing here can.
- **Emails or texts**, as in release 1.

## Approaches looked at
- *Title check as a job in the existing CI:* no new file, but each corrected title would rerun 17 minutes of tests. Left out.
- *The panel asks GitHub which commits are live:* one more question per round against the limit of 60 an hour. The list it already fetches is enough.

## Risks
- **A required check that never reports blocks every merge.** So it becomes required only after it has run. Going back: take it out of the rule on GitHub, one setting.
- **"(no row)" can be used to get past the check.** The page lists those pull requests of the last 30 days, so it shows.

## Verify
- Tests for every line of the title table and each new way of writing rows; the 299 real titles give no wrong row.
- Tests for each condition in parts 2 and 3, one second and one day either side of the limits; a rollback; a missing or broken `deploy-status.json`.
- On GitHub: a draft pull request without a row fails, and passes once its title is corrected.
- Live: after the deploy, this row itself is flagged until it is updated.
- `make test-all`, then the dev stack check, before the merge.

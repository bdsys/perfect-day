# Backlog and status report in the admin panel (row 171)

**Status:** approved by Andrew, 2026-12-31. Not built yet. Creating the `backlog` branch on GitHub, merging and deploying each need his yes.

## Why

Andrew wants to see the backlog and where things stand in the admin panel, and every Claude agent has to keep it current. On 2026-12-31 at least seven tracker rows had a status that was no longer true. Asking agents to remember has not been enough, so the page has to notice stale items itself.

**Goals:** one place that shows what is being worked on, what waits for Andrew, what needs attention and what comes next; an update takes one command and no pull request; it works from cloud sessions too.
**Not in it:** editing from the panel; emails or texts; a private repository; time estimates.
**A failure even if it works:** a page that looks current and isn't; agents spending more effort on notes than on the work.

## Approaches

- **A. Files on `main`:** a pull request for every status change. Not chosen: 12 notes-only pull requests on 2026-12-30 and 31.
- **B. Our own database:** private, and editable from the panel. Not chosen: Andrew prefers git, and cloud agents can't reach the NUC.
- **C. Files on a branch named `backlog`, shown by the panel. Chosen by Andrew, 2026-12-31**, including that it stays public. The rules on `main` don't cover other branches, and cloud sessions may push to any branch: <https://code.claude.com/docs/en/cloud-environments.md#github-proxy>.

## The branch

`backlog` has its own history, separate from `main`, and holds only:

- `items/<id>.md`, one file per item. The ids stay as they are (`160`, `25.4`, `AI-3`).
- `order.md`: the ids in the order Andrew agreed, one per line.
- `README.md`: what this is, and that it is public.

An item:

    title: Browser protections on the public site
    state: ready
    waits_on:
    due:
    size: S
    prs: 365
    updated: 2026-12-31T19:00Z

    The text of the row, as it is today.

**States:** `idea`, `ready`, `design`, `building`, `waiting`, `live` (deployed, checks open), `done`, `dropped`. `waits_on` is `Andrew` or another item's id. Long designs stay in `docs/superpowers/specs/` on `main` and go through pull requests as now.

A GitHub rule stops the branch from being deleted or its history from being rewritten.

## The command: `scripts/backlog.py`

`list`, `show 160`, `set 160 state=live prs+=381 --note "…"`, `add "title"`, `move 164 --after 160`, `check`.

- Python's standard library only, so it runs in any session without setup.
- It writes a commit straight to the branch and never touches the files or the branch the session has checked out.
- If somebody pushed first, it fetches, applies the change again and retries, five times at most. `add` takes the next free number the same way, so two sessions can't take the same one.
- It sets `updated` itself. It refuses an unknown state, and text that looks like a secret, an email address or a home network address.

## How agents keep it current

- `CLAUDE.md`: update an item when its state changes, after a merge and after a deploy; never write personal details; never edit the old tracker.
- A start-up step in `.claude/settings.json` shows each session the order, what is being built and what is flagged. Today git ignores all of `.claude/`; only this one file would be added. Cloud sessions with one repository run it; sessions that don't still have `CLAUDE.md`.

## The panel

**A "Backlog" page**, behind the same sign-in and home-network lock, made to work on a phone:

    Status report · read from GitHub 3 minutes ago
    1 being built · 3 wait for you · 2 need attention

    Wait for you       150  Automatic photos: iPhone test numbers
    Need attention     135  Grafana trial: due 2027-01-04
    In order           1.  153  Stop failed page loads     building
                       2.  160  Block embedding            ready
    Everything else    by state, done and dropped folded away
    Last changes       the ten items updated most recently

A tap opens the item: its text, its pull requests and a link to its history on GitHub. The home page gets a small Backlog card with the three counts.

**Needs attention means:**
- a pull request that names the row was merged after the item was last updated;
- it is `building` and unchanged for 3 days;
- `due` is within 7 days, or has passed;
- the file can't be read. It is shown as broken, never left out.

This stays out of the home page's "Needs attention" box, which is about the live site.

**Reading GitHub:** a small loop in the admin app downloads the branch every 5 minutes and the merged pull requests every 15. The repository is public, so the NUC needs no key. The last good copy is kept in the database. If GitHub can't be reached, the page shows that copy and its age, in amber after an hour. Size limits apply to the download, and item text is shown as plain text, so nothing in a file can run in the panel.

## Moving over

1. A script turns every row of `POC_PHASE2_TODO.md` and every unbuilt idea in `docs/BACKLOG.md` into an item, with its text unchanged. States are set by hand for open rows. It fails if a row is missing afterwards.
2. The order of 2026-12-31 goes into `order.md`. The 15 proposed drops stay open until Andrew decides.
3. Both old files get a line at the top, "archive, see the `backlog` branch", in the same pull request as the `CLAUDE.md` change. Other sessions are told first, and none may have an open pull request that edits the tracker.

## Goal and promise

It serves the core goal only indirectly: less of Andrew's time goes to keeping track. **Promise to families:** not touched. No family data is read or sent; the NUC only downloads a public repository.

## Verify

- Unit tests: reading items, broken files, each attention rule, the refusals.
- Two updates at the same moment both arrive, and two `add`s get different numbers (test with a local git remote).
- The command leaves a dirty checkout exactly as it was.
- The number of items equals the number of old rows and ideas, and their text is identical.
- Panel tests: signed out, GitHub down, an old copy, text with HTML in it.
- `make test-all`, then the dev stack check. After the deploy: change an item from Andrew's PC and from a cloud session, and see both on the panel within 5 minutes; Andrew looks on his phone.

## Claude's calls, easy to change

The state names, 3 days, 7 days, the 5 and 15 minute reads, plain text instead of formatted text, and no editing from the panel in the first release.

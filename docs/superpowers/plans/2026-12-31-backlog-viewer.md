# Backlog and Status Report in the Admin Panel: Implementation Plan (row 171)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The backlog lives in files on a `backlog` branch that any Claude agent updates with one command, and the admin panel shows it with a status report that flags stale items.

**Architecture:** One standard-library module reads and writes item files; the command and the panel both use it. The command commits to `backlog` with git plumbing, never touching the checkout. A loop in the admin app downloads the branch and the merged pull requests from public GitHub into `admin_status`; the pages read only that copy.

**Tech Stack:** Python (command: 3.12 or later, no packages), git, FastAPI, Jinja2, httpx, SQLAlchemy, pytest.

**Spec:** `docs/superpowers/specs/2026-12-31-backlog-viewer-design.md`

## Global Constraints

- States: `idea`, `ready`, `design`, `building`, `waiting`, `live`, `done`, `dropped`. Closed means `done` or `dropped`.
- Fields, in this order: `title`, `state`, `waits_on`, `due`, `size`, `prs`, `updated`; a blank line; the text.
- `waits_on` is empty, `Andrew` or an item id. `size` is empty, `S`, `M` or `L`. `due` is `YYYY-MM-DD`. `prs` is numbers separated by commas.
- `updated` is UTC. Written with seconds (`2026-12-31T19:00:05Z`); read with or without them.
- Ids match `^(?:[A-Z]{1,2}-)?\d{1,4}(?:\.\d{1,2})?$`.
- Quiet after 3 days; due within 7 days; branch read every 5 minutes, pull requests every 15; amber after 1 hour.
- No GitHub key on the NUC. No editing from the panel. No emails or texts. Item text is shown as plain text.
- Backlog flags never reach the home page's "Needs attention" box or `health_watch`.
- The repository is public: no personal details in items, tests or commits.
- Creating the `backlog` branch or its rule on GitHub, merging and deploying each need Andrew's yes.
- On this PC: one light job at a time, one test worker, and nothing heavy while another session says so in `~/perfect-day-autonomous-2026-12-22.md`.

## Review Focus

1. An agent runs the command from a checkout with uncommitted work, in the middle of a merge: nothing there changes (Task 2).
2. Somebody edits a file on GitHub by hand and breaks it, or adds Windows line endings: it shows as broken, or reads fine; the page never fails (Tasks 1, 4).
3. GitHub answers with an error page, half a download or an empty branch: the last good copy stays (Task 3).
4. A pull request title names several rows ("rows 35, 129"), or a number that isn't a row: the right items are flagged and no others (Task 3).
5. No connection, or no `backlog` branch yet, when a session starts: the start-up step says so in one line, within 20 seconds, and the session carries on (Task 2).

## Files

| File | Job |
|---|---|
| `apps/api/app/admin/backlog_files.py` | Item format: read, write, check. Standard library only |
| `scripts/backlog.py` | The command |
| `apps/api/app/admin/backlog_source.py` | Download from GitHub, keep the last good copy, the loop |
| `apps/api/app/admin/backlog_report.py` | Attention rules and what the page shows |
| `apps/api/app/admin/backlog_page.py`, `templates/backlog.html`, `templates/backlog_item.html` | The pages |
| `scripts/backlog_import.py` | The move, used once |

---

### Task 1: The item format

**Files:** Create `apps/api/app/admin/backlog_files.py`; Test `apps/api/tests/unit/test_backlog_files.py`

**Interfaces (produces):**

```python
STATES: tuple[str, ...]; CLOSED: frozenset[str]; ID_RE: re.Pattern[str]
class BadItem(ValueError)
@dataclass(frozen=True)
class Item:
    id: str; title: str; state: str; waits_on: str; due: date | None
    size: str; prs: tuple[int, ...]; updated: datetime; body: str
def parse_item(item_id: str, text: str) -> Item      # raises BadItem, message names the field
def render_item(item: Item) -> str
def parse_order(text: str) -> list[str]              # skips blank lines and lines starting with '#'
def refusal(text: str) -> str | None                 # why new text may not be published, else None
```

- [ ] **Step 1: Failing tests**
  - `test_round_trip`: `parse_item(id, render_item(item)) == item`, with `|`, `:`, `<b>` and blank lines in the body.
  - `test_reads_windows_line_endings_and_minutes`: `\r\n` text with `updated: 2026-12-31T19:00Z` parses.
  - `test_bad_items` (parametrized): missing title, state `finished`, due `soon`, waits_on `somebody`, size `XL`, prs `abc`, an unknown field, no blank line: each raises `BadItem` naming the field.
  - `test_refusal` (parametrized). Refused: `someone@gmail.com`, `192.168.1.20`, `10.0.0.4`, `172.16.3.1`, and values starting `ghp_`, `github_pat_`, `sk-ant-`, `AKIA`, `glsa_`, `glc_`, or `-----BEGIN`. Allowed: `op@example.com`, `no-reply@perfectday.andrewlass.com`, `172.40.0.1`, a commit id, `@types/node`. Build the key-like samples by joining strings, so secret scanning doesn't flag the test.
- [ ] **Step 2:** `cd apps/api && ../../.venv/bin/pytest tests/unit/test_backlog_files.py -q`. Expected: FAIL, no module.
- [ ] **Step 3:** Implement. Nothing newer than Python 3.12 and nothing outside the standard library.
- [ ] **Step 4:** Same command. Expected: PASS.
- [ ] **Step 5:** Commit `feat(backlog): the item file format (row 171)`.

### Task 2: The command and the start-up step

**Files:** Create `scripts/backlog.py`, `.claude/settings.json`; Modify `.gitignore`; Test `apps/api/tests/unit/test_backlog_cli.py`

**Interfaces:** Consumes Task 1 (puts `apps/api` on `sys.path`; `app/__init__.py` and `app/admin/__init__.py` import nothing). Produces:

```
backlog.py list [--state S] | show ID | check | brief
backlog.py set ID [state=… waits_on=… due=… size=… title=… prs+=N] [--note TEXT]
backlog.py add TITLE [--state idea] [--note TEXT]
backlog.py move ID (--after ID | --first | --off)
```

```python
def read_branch(repo: Path) -> tuple[str, dict[str, str]]            # commit, path -> text
def commit_change(repo: Path, change: Callable[[dict[str, str]], dict[str, str]], message: str) -> str
```

`change` gets the branch's files and returns only the changed ones. `commit_change` fetches `+refs/heads/backlog:refs/remotes/origin/backlog`, builds the commit with a temporary `GIT_INDEX_FILE` (`read-tree`, `hash-object -w`, `update-index --cacheinfo`, `write-tree`, `commit-tree`), and pushes `<commit>:refs/heads/backlog`. A push refused because the branch moved starts again from the fetch, five times at most; any other failure stops with git's message.

- [ ] **Step 1: Failing tests**, against a bare repository in `tmp_path`, seeded with two items and `order.md`
  - `test_set_updates_state_prs_note_and_time`: the pushed file has the new state, `381` added once to `prs`, `**2026-12-31:** text` at the end, and a new `updated`.
  - `test_checkout_is_untouched`: with a staged file, an unstaged edit, an untracked file and a `MERGE_HEAD`, `git status --porcelain=v2 --branch` and `HEAD` are the same before and after.
  - `test_two_writers_both_arrive`: a second clone pushes between fetch and push (hook it in by wrapping `change`); both changes are on the branch.
  - `test_two_adds_get_different_numbers`: the same race with `add`; the ids are the highest whole number plus 1 and plus 2.
  - `test_gives_up_after_five_races`: exit 1, and nothing of it is on the branch.
  - `test_refuses`: an unknown state, an unknown id, `move --after` an id not in the order, and a note holding `someone@gmail.com`: exit 1 with a reason, no commit. `set` checks only the new text, so an old item that already holds an address can still be updated.
  - `test_brief`: prints the order with states, what is `building`, and what is overdue. With no `backlog` branch, and with an unreachable remote, it prints one line and exits 0.
- [ ] **Step 2:** `cd apps/api && ../../.venv/bin/pytest tests/unit/test_backlog_cli.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement. `brief` gives git 15 seconds. Commit messages read `171: state ready -> building`.
- [ ] **Step 4:** `.gitignore`: replace `.claude/` with `.claude/*` and `!.claude/settings.json`. The file holds only a `SessionStart` hook that runs `python3 "$CLAUDE_PROJECT_DIR"/scripts/backlog.py brief`, with `timeout` 20. Check: `git check-ignore .claude/settings.local.json` still prints the path.
- [ ] **Step 5:** Tests again. Expected: PASS. Commit `feat(backlog): one command to update the backlog (row 171)`.

### Task 3: Reading GitHub, and the attention rules

**Files:** Create `apps/api/app/admin/backlog_source.py`, `apps/api/app/admin/backlog_report.py`; Modify `apps/api/app/admin/config.py`, `status_store.py`, `main.py`, `docker-compose.nuc.yml`; Test `apps/api/tests/unit/test_backlog_source.py`, `test_backlog_report.py`

**Interfaces (produces):**

```python
# config.py: admin_backlog_repo: str = ""   (empty: not read here; the NUC file sets bdsys/perfect-day)
# status_store.py: BACKLOG = "backlog_copy"; BACKLOG_PRS = "backlog_prs"
@dataclass(frozen=True)
class MergedPr: number: int; title: str; merged_at: datetime
def unpack(archive: bytes) -> dict[str, str]                       # raises BadDownload
def rows_named(title: str) -> set[str]
def fetch_files(client: httpx.Client, repo: str) -> dict[str, str]
def fetch_prs(client: httpx.Client, repo: str) -> list[MergedPr]
def run_forever(stop: threading.Event) -> None

@dataclass(frozen=True)
class Flag: item_id: str; title: str; reason: str
@dataclass(frozen=True)
class Report:
    fetched_at: datetime | None; stale: bool; counts: dict[str, int]
    waiting: list[Item]; flags: list[Flag]; ordered: list[Item]
    rest: dict[str, list[Item]]; recent: list[Item]
def build_report(files: dict[str, str], prs: list[MergedPr], fetched_at: datetime | None, now: datetime) -> Report
```

`counts` has the keys `building`, `waiting`, `flags`. The branch comes from `https://codeload.github.com/{repo}/tar.gz/refs/heads/backlog`, the pull requests from `https://api.github.com/repos/{repo}/pulls?state=closed&base=main&sort=updated&direction=desc&per_page=100`.

- [ ] **Step 1: Failing tests, source**
  - `test_unpack`: takes `items/*.md`, `order.md` and `README.md`, without the top folder.
  - `test_unpack_refuses` (parametrized): more than 5 MB packed, more than 10 MB unpacked, a file over 200 KB, more than 1,000 files, a cut-off archive, an HTML page, no items at all: `BadDownload`. Links and `../` paths are skipped.
  - `test_rows_named`: `(row 166)` gives 166; `rows 35, 129` and `rows 166 and 167` both; `(row 135 item 3)` only 135; `Row 25.4:` gives 25.4; `Next.js 16.5.3`, `borrow 12` and `#343` give nothing.
  - `test_failed_read_keeps_the_last_copy`: after one good read, a 500, a timeout and an HTML page leave the stored copy and its `fetched_at` as they were, and log one warning without a stack trace.
- [ ] **Step 2: Failing tests, report** (`now` fixed)
  - `test_flags_merged_pr_after_update`: a PR merged 1 second after `updated` flags; 1 second before does not; closed items never do.
  - `test_flags_quiet_building`: 3 days exactly flags, one second less does not; only `building`.
  - `test_flags_due`: 7 days ahead flags, 8 does not, a passed date says "was due"; closed items never do.
  - `test_broken_file_is_flagged_not_lost`: a bad file, and an id in `order.md` without a file, each give one flag; the rest of the report is complete.
  - `test_waiting_is_only_andrew`: `waits_on: 137` is not in `waiting`.
  - `test_stale_after_an_hour`, and `test_no_copy_yet` (`fetched_at` None: empty report, no error).
- [ ] **Step 3:** `cd apps/api && ../../.venv/bin/pytest tests/unit/test_backlog_source.py tests/unit/test_backlog_report.py -q`. Expected: FAIL.
- [ ] **Step 4:** Implement. `run_forever` starts in `main.py`'s `lifespan` only when `admin_backlog_repo` is set, in its own thread, and never dies, like `health_watch.run_forever`. Timeouts 10 seconds. Read the body in pieces and stop at 5 MB.
- [ ] **Step 5:** Tests again, then `../../.venv/bin/mypy app`. Expected: PASS. Commit `feat(admin): read the backlog from GitHub and flag what is stale (row 171)`.

### Task 4: The pages

**Files:** Create `apps/api/app/admin/backlog_page.py`, `templates/backlog.html`, `templates/backlog_item.html`; Modify `main.py`, `pages.py`, `templates/base.html`, `templates/home.html`, `static/admin.css`; Test `apps/api/tests/integration/test_admin_backlog.py`

**Interfaces:** Consumes `build_report`, `status_store.BACKLOG`, `BACKLOG_PRS`. Produces `GET /backlog`, `GET /backlog/{item_id}`, and `def summary(db: Session, now: datetime) -> Report | None` for the home page (None when `admin_backlog_repo` is empty or the copy can't be read).

- [ ] **Step 1: Failing tests**, using `admin_client`, `make_admin`, `admin_sign_in`
  - `test_needs_sign_in`: both addresses answer 303 to `/login`.
  - `test_page_sections_in_order`: "Wait for you", "Need attention", "In order", "Everything else", "Last changes"; done and dropped are inside `<details>` without `open`.
  - `test_item_page`: text, pull request links, and the history link `https://github.com/<repo>/commits/backlog/items/160.md`.
  - `test_text_cannot_run`: a title and a text holding `<script>alert(1)</script>` appear escaped.
  - `test_unknown_or_odd_id_is_404`: `/backlog/9999` and `/backlog/..%2Forder`.
  - `test_not_read_here` and `test_no_copy_yet`: 200 with a plain sentence.
  - `test_old_copy_says_so`: a 2-hour-old copy shows its age with the `warning` style.
  - `test_home_card_and_attention_stay_apart`: the home page shows the three counts; a flagged item is not in its "Needs attention" box.
- [ ] **Step 2:** `cd apps/api && ../../.venv/bin/pytest tests/integration/test_admin_backlog.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement. "Backlog" goes in the navigation after "Logs". Text is shown with `white-space: pre-wrap` and wraps long words. Only colours already in `admin.css`.
- [ ] **Step 4:** Tests again, with `tests/unit/test_admin_css.py` and `tests/integration/test_admin_home.py`. Expected: PASS.
- [ ] **Step 5:** Look at both pages at 390 and 1,280 pixels wide, light and dark, with made-up items: no sideways scroll. Commit `feat(admin): Backlog page and status report (row 171)`.

### Task 5: The move

**Files:** Create `scripts/backlog_import.py`; Modify `CLAUDE.md`, `POC_PHASE2_TODO.md`, `docs/BACKLOG.md`, `deploy/nuc-ops.md` (§ B-Admin), `design/01-architecture.md`; Test `apps/api/tests/unit/test_backlog_import.py`

**Interfaces (produces):** `def items_from_tracker(text: str) -> list[Item]`, `def items_from_ideas(text: str) -> list[Item]`, and a `main` that writes the files to a folder, never to GitHub.

Rules:
- Take rows only from the tables whose header ends in `| Status |` (166 on 2026-12-31, all ids different). A row can run over several lines (row 41): it ends where the next row or the end of the table begins.
- The text of an item is the row's text, a blank line, `**Status so far:** ` and its status cell. Title: the first bold text, else the first sentence, cut at 90 characters.
- Every tracker row is `done` except those below.
- From `docs/BACKLOG.md`: all 28 except what is built (the navigation toolbar, P-1, P-7), so 25 items, state `idea`. P-5 is only its tags part.

| State | Rows |
|---|---|
| `building` | 161, 171 |
| `ready` | 58 (due 2027-01-31), 63, 135 (due 2027-01-04), 160 |
| `design` | 100, 140, 169 |
| `waiting` on Andrew | 39, 45, 75, 83, 96, 137, 139, 150 |
| `waiting` on a row | 103 (39), 138 (137), 153 (161) |
| `live` | 35 (due 2026-12-31), 127, 129, 132, 156, 159 (waits on Andrew) |
| `idea` | 25.4, 44 (due 2027-11-16), 85, 86, 136, 143, 144, 163, 164, 167, 168, 170 |

`order.md`: 161, 153, 160, 169, 100, 140, 150, 170. Read the open rows again on the day of the move: other sessions may have changed them.

- [ ] **Step 1: Failing tests**, on the real files
  - `test_every_row_once_and_unchanged`: joining each item's text and status gives back the row exactly, and the ids equal the ids in the tables.
  - `test_ideas`: 25 items with the original text.
  - `test_output_reads_back`: every file parses with `parse_item`, and every id in `order.md` has a file.
- [ ] **Step 2:** `cd apps/api && ../../.venv/bin/pytest tests/unit/test_backlog_import.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement, tests PASS.
- [ ] **Step 4: Documents.** `CLAUDE.md` gets a "Backlog" section: where it is, the command, update after a state change, a merge and a deploy, name the row in every pull request title, no personal details, the old files are an archive. The two old files get `**Archive since <date>.** The backlog is on the backlog branch; use scripts/backlog.py.` as their first line under the title. The architecture document waits until it works in production.
- [ ] **Step 5:** Commit `feat(backlog): move the tracker and ideas into items (row 171)`.

### Task 6: Checks and release

- [ ] **Step 1:** Review the whole branch against the spec. Fix what is found, test first. Read the diff for personal details.
- [ ] **Step 2:** Ask Andrew for the push. Open a draft pull request; GitHub runs the full checks. Expected: all green.
- [ ] **Step 3:** When no other session is running anything heavy, and with Andrew's OK: `make test-all TEST_WORKERS=1`, then `make up`, `make migrate`, `make down`, `make up`, `make test-smoke`, `make down`. Expected: all pass, smoke 17/17.
- [ ] **Step 4: Ask Andrew for the move, the merge and the deploy.** Tell the other sessions in the shared log, and check that no open pull request edits the tracker. Then: run the import on the newest `main`; create `backlog` with no shared history (`commit-tree` without a parent) and push it; add a GitHub rule for `backlog` with `deletion` and `non_fast_forward`; merge; deploy with `40-update.sh`.
- [ ] **Step 5: Verify live.** `backlog.py check` finds nothing. The panel shows as many items as were imported. A change from this PC and one from a cloud session both appear within 5 minutes. An unsigned visit gets the sign-in page. Admin memory is within 20 MB of the 146 MB it used on 2026-12-31. Andrew looks on his phone.
- [ ] **Step 6:** Remove `scripts/backlog_import.py` and its test in a later pull request. Update the architecture document.

**Going back:** `50-rollback.sh` takes the page away; the old tracker is still in `main`, and its first line can be reverted. The branch can stay, as nothing else reads it.

## Rulings made while planning

- "A pull request was merged after the last update" and "due" flag only open items; the spec doesn't say so. Otherwise every follow-up to a finished row would flag it.
- `updated` has seconds, where the spec's example has minutes, so an update made just after a merge counts as later.
- The secret check looks only at new text: some old rows already hold addresses, are already public, and must still be updatable.

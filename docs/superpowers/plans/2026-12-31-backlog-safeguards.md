# Backlog Safeguards: Implementation Plan (row 172)

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans, task by task, test first.

**Goal:** a skipped backlog update becomes visible: every pull request names its row, a deploy flags what it put live, and nothing sits untouched for over 30 days.

**Architecture:** the reading of titles and all flag rules stay in `app/admin/backlog_report.py` (standard library only), used by the page, the start-up step and the new GitHub check.

**Spec:** `docs/superpowers/specs/2026-12-31-backlog-safeguards-design.md`

## Global Constraints
- `backlog_report.py`, `scripts/backlog.py` and `scripts/ci/pr_title.py`: standard library only, Python 3.12.
- Titles are untrusted: environment variable in the workflow, escaped or cleaned wherever shown.
- No migration. A stored copy from release 1 must still be readable.
- Nothing is pushed, merged, deployed or made required without Andrew's yes.

## Review Focus
1. A title with numbers that aren't rows ("row 160 and 3 more fixes", "Next.js 16.5.3"): no wrong row.
2. The backlog branch can't be fetched during the check: it fails with a reason, never passes.
3. The stored copy is from release 1, or `deploy-status.json` is missing, broken, failed or rolled back: the page works and says what it can't check.
4. Every item older than 30 days at once: one folded line; the counts at the top stay useful.

### Task 1: Reading titles
**Files:** `app/admin/backlog_report.py`; test `tests/unit/test_backlog_report.py`, `test_backlog_source.py`
**Produces:** `rows_named(title) -> set[str]` (wider), `says_no_row(title) -> bool`
- [ ] Failing tests for: "rows 156 to 158", "rows 156-158", "rows 171/172", "rows 35 & 129", "row #160", "ROW 160"; "(row 63, 2 fixes)" and "row 160 and 3 more fixes" name one row; "rows 9 to 2000" names only its two ends; "(no row)" in any case. Implement, pass. Compare old and new on the real merged titles and read every difference. Commit.

### Task 2: The GitHub check
**Files:** create `scripts/ci/pr_title.py`, `.github/workflows/pr-title.yml`; test `tests/unit/test_pr_title.py`
**Produces:** `problem(title: str, author: str, known: set[str]) -> str | None`; `main() -> int` reading `PR_TITLE`, `PR_AUTHOR`; job name `Row in title`
- [ ] Failing tests for every line of the spec's table, a fetch that fails, and a workflow test: the title never appears inside `run:`, the events include `edited`. Implement, pass. Commit.

### Task 3: What is live, and what was forgotten
**Files:** `backlog_report.py`, `backlog_source.py`, `backlog_page.py`, `templates/backlog.html`, `home.html`, `scripts/backlog.py`, `scripts/nuc/lib/status.sh`, `scripts/nuc/50-rollback.sh`; tests beside each
**Produces:** `MergedPr.sha: str = ""`, `Deploy(commit: str, at: datetime)`, `build_report(..., deploy: Deploy | None = None)`, `Report.live_known: bool`, `Report.untouched: list[Item]`, `Report.no_row: list[MergedPr]`, `status_mark_rollback <sha>`
- [ ] Failing tests for each condition and limit, then implement, pass. Look at the page at 390 and 1,280 pixels. Commit.

### Task 4: Documents, checks, release
- [ ] `CLAUDE.md` § Backlog, `deploy/nuc-ops.md`, this row. Unit suite, lint, types, script tests touched. Review of the branch.
- [ ] Ask Andrew: push and draft pull request; then the full local run and dev stack check; then merge, deploy and making `Row in title` required, after it has been seen to fail and to pass.

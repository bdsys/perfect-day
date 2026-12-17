# Admin logs follow-ups (row 117) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Needs attention says what to look at; log rules on an admin page (don't count / don't keep); a live, colour-fading Logs page; complete tracebacks; a pretty/raw side panel.

**Architecture:** Cards carry findings (reason + what to do). Rules live in the app database (`log_rules`), are applied at read time for "don't count", and are written to a TSV file the Fluent Bit Lua filter rereads every minute for "don't keep". The Logs page gets a static script that polls a rows endpoint.

**Tech Stack:** FastAPI + Jinja admin panel, SQLAlchemy/Alembic, Celery, Fluent Bit 5.2.2 Lua + multiline filter, vanilla JS (CSP `default-src 'self'`).

**Spec:** docs/superpowers/specs/2026-12-17-admin-logs-followups-design.md

## Global Constraints

- Rule text: 3 to 200 characters, no tab or newline; match = message contains text, case ignored; service and severities optional.
- Actions: `quiet` ("Don't count"), `drop` ("Don't keep").
- Starting rules: drop `nuc:kernel` "[UFW "; drop `nuc:kernel` `profile="who"`; drop `nuc:kernel` `profile="/usr/sbin/cupsd"`; quiet `nuc:docker.service` "error unmounting container", "reading from a closed fifo", "is already in progress".
- Refresh every 10 s; colour full strength under 5 min, faint by 24 h; critical red, error orange, warning amber.
- No inline script or style (CSP); the side panel builds DOM with text nodes only.
- The rules file is reread at most once a minute; a missing file drops nothing.

## Review Focus

- A drop rule must never drop lines from a service it doesn't name when a service is set, and a rule with only common text (e.g. "error") is shown with its preview count before it can be saved.
- Rule text with `%`, `_`, quotes or backslashes must match literally (SQL ILIKE escaping; Lua plain find).
- The rules file being missing, empty or half-written must not break Fluent Bit or drop everything.
- A log line containing `<script>` or `</template>` must render as text in the table and the side panel.
- Auto-refresh must not duplicate rows that share the newest time, and must stop on older pages.

---

### Task 1: Findings and clear Needs attention

**Files:** Modify `apps/api/app/admin/cards.py`, `apps/api/app/admin/health_watch.py`. Tests: `apps/api/tests/unit/test_admin_cards.py` (or the existing cards test file), `apps/api/tests/unit/test_health_watch.py`.

**Interfaces:** Produces `Finding(code: str, state: State, text: str)`; `Card.findings: list[Finding]` (default empty); `items_from_cards` keys `<card-key>:<code>` per finding plus `<card-key>` for the card; `attention` lists one item per finding, text `"<Title>: <finding text>"`.

- [ ] Tests: drill never → finding "No restore drill has ever been run. Run one: deploy/nuc-ops.md § B7."; each rule in spec § 1 gives its finding; Site service down → "Site: Worker is down."; attention lists findings with since per finding key; a card whose state is not ok but has no finding (shouldn't happen) still shows its note or "needs a look" as a fallback.
- [ ] Run: FAIL. Implement. Run: PASS. Commit.

### Task 2: Rules model, migration and matcher

**Files:** Create `apps/api/app/services/log_rules.py`, `apps/api/alembic/versions/0041_log_rules.py`. Modify `apps/api/app/models/__init__.py`. Tests: `tests/unit/test_log_rules.py`, `tests/integration/test_log_rules_migration.py` (or within an existing migration test).

**Interfaces:** Model `LogRule` (table `log_rules`); `matches(rule, service, severity, message) -> bool`; `rules_tsv(rules) -> str` (drop rules only; fields service, comma-joined severities, lowered text); `quiet_sql(rules) -> tuple[str, dict]` (an SQL predicate on `log_lines` matching any quiet rule, ILIKE with `%`, `_` and `\` escaped); `validate_rule(action, contains, service, severities) -> list[str]` (errors).

- [ ] Tests: case-insensitive contains; service and severities limit; `%`/`_`/`\` literal in SQL (integration against a logs DB); TSV escapes nothing because tabs/newlines are refused; validation messages; the migration seeds the six starting rules and downgrades cleanly.
- [ ] Run: FAIL. Implement. Run: PASS. Commit.

### Task 3: Collector: rules file and complete tracebacks

**Files:** Modify `deploy/fluent-bit/perfect-day.lua`, `deploy/fluent-bit/fluent-bit.yaml`, `docker-compose.nuc.yml` (volume `log_rules`: admin `/var/lib/perfect-day/log-rules` rw, logs `/fluent-bit/rules` ro; admin env `LOG_RULES_FILE=/var/lib/perfect-day/log-rules/rules.tsv`). Tests: `scripts/nuc/tests/fluent-bit-filter.test.sh` (rules cases), new `scripts/nuc/tests/fluent-bit-multiline.test.sh`, `scripts/nuc/tests/compose-nuc.test.sh`.

**Interfaces:** Lua reads `/fluent-bit/rules/rules.tsv` at most every 60 s; multiline parser `pd_python` on tag `perfect-day/*` before the Lua filter.

- [ ] Tests: a drop rule for `nuc:kernel` "[UFW " drops a UFW kernel line and keeps a non-matching kernel line; a rule naming another service doesn't drop; missing file → nothing dropped; a half line (no tabs) is ignored; multiline: a real python container's traceback (with a chained exception) via the fluentd driver arrives as one record ending in the final exception, the JSON lines around it untouched; compose: the volume mounts and env.
- [ ] Run: FAIL. Implement. Run: PASS. Commit.

### Task 4: Rules page, file writer and deleting dropped lines

**Files:** Create `apps/api/app/admin/log_rules_page.py`, `templates/log_rules.html`, `templates/log_rule_form.html`, `apps/api/app/workers/log_rules.py`. Modify `apps/api/app/admin/main.py`, `apps/api/app/admin/config.py` (`log_rules_file: str = ""`), `apps/api/app/admin/health_watch.py` (rewrite the file each round), `apps/api/app/workers/log_retention.py` (nightly prune also deletes drop-rule matches), `apps/api/app/workers/celery_app.py`. Tests: `tests/integration/test_admin_log_rules.py`, `tests/integration/test_log_retention.py`.

**Interfaces:** Routes `GET /log-rules`, `GET /log-rules/new` (query prefill), `POST /log-rules/preview`, `POST /log-rules`, `GET/POST /log-rules/{id}/edit`, `POST /log-rules/{id}/delete`; `write_rules_file(path, rules) -> None` (atomic: temp file + rename); Celery task `app.workers.log_rules.delete_dropped(rule_id)`; `delete_matching(url, rule, batch=5000) -> int`.

- [ ] Tests: list shows starting rules with 24 h counts; add needs a preview first (preview shows the count and newest five, escaped); invalid text refused with a message; edit; delete; each change audited; CSRF refused without token; the file holds exactly the drop rules after each change; saving a drop rule queues deletion; `delete_matching` deletes only matching lines (service and severity respected, `%` literal); the prune applies drop rules.
- [ ] Run: FAIL. Implement. Run: PASS. Commit.

### Task 5: Live Logs page and side panel

**Files:** Modify `apps/api/app/admin/logs.py`, `templates/logs.html`, `static/admin.css`. Create `static/logs.js`, `templates/log_rows.html` (the rows partial). Tests: `tests/integration/test_admin_logs.py`, `tests/unit/test_health_watch.py` (count without quiet).

**Interfaces:** `LogLine` gains `tag`, `data` (the whole record), `known: bool`, `age_class: str` (`age-0` … `age-5`); `error_count(engine, since, now, quiet=rules)` excludes quiet matches; `GET /logs/rows?<filters>&after=<iso>` returns the rows partial for lines newer than `after` (strictly newer, plus same-time lines not already shown, by a `seen` count); `LogFilter` gains `hide_known: bool`.

- [ ] Tests: rows partial returns only newer lines; same-time lines not duplicated; severity and age classes present; "known" tag on a quiet match and hidden with `hide_known`; error count leaves quiet matches out; each row carries its record as JSON in a `<script type="application/json">`-free form (a `data-record` attribute, escaped) and `</template>`/`<script>` in a line stays text; the page includes `/static/logs.js` and no inline script.
- [ ] Run: FAIL. Implement. Run: PASS. Commit.

### Task 6: Docs and tracker

`design/08` § Collected logs (rules, starting rules, fewer lines kept), `deploy/nuc-ops.md` § B-Logs (the rules page, the file, what to do if a rule hides too much), `design/02` (`log_rules`), tracker row 117 built.

### Task 7: Ship

`make test-all`, dev-stack check, PR, CI, merge; backup; deploy; verify per spec § Verification.

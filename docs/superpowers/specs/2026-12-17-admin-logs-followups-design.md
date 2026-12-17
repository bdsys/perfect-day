# Admin logs, follow-ups (tracker row 117)

Andrew, 2026-12-17, after checking row 115 on the NUC. Builds on `docs/superpowers/specs/2026-12-16-admin-logs-design.md`. Approach for rules chosen by Andrew: **option 2**: rules managed on an admin page, handed to the log collector so "don't keep" lines are never stored.

## Why

Row 115 works, but:
1. Needs attention says "Backups: needs a look (warning)". Andrew: "it's not clear what needs to be looked at ... Be more clear."
2. The Logs page is a static list. Andrew wants it to refresh itself, highlight new rows, and colour each severity, fading with age ("critical new is red ... older crits are red but fainter red").
3. Known harmless errors (Docker's container teardown after a deploy) count in "N errors in the last hour". Andrew: "hide known harmless errors/false positives from the count."
4. The kernel's firewall lines (about 4,300 a day, with home network addresses and device IDs) and other programs' AppArmor denials are noise. Andrew: "get rid of them". And: "make it configurable ... so it's not a code change every time when I want to hide false positives or annoying logs."
5. A crash shows "Traceback (most recent call last):" without the final error. Andrew wants complete entries, and a side panel with a pretty view of the line's JSON and a raw view, "sort of matches Kibana". Kibana was considered and rejected: it needs Elasticsearch, too heavy for the shared 8 GB NUC; the lighter options if outgrown are VictoriaLogs or Grafana with Loki.

Core goal (design/00-vision.md): a diary that runs untouched depends on Andrew seeing real faults quickly and not learning to ignore the panel. This serves that. Promise to families: not touched; logs stay on the NUC and fewer of them are kept.

## Goals

- Every Needs attention item names the problem and what to do.
- Log rules Andrew adds, edits and removes on an admin page, with no code change: **don't count** (kept and shown, tagged "known", left out of the error count) and **don't keep** (dropped by the collector before storage).
- The Logs page refreshes itself, highlights new rows, colours by severity and fades with age.
- Python tracebacks arrive as one entry; a side panel shows any line pretty and raw.

## Non-goals and anti-goals

- No regular expressions in rules (a typo must not hide everything); no new service; no Kibana or Elasticsearch.
- Anti-goal: a rule that silently hides real problems. Every rule shows what it matches before it is saved, and rules are listed in one place.
- Anti-goal: a stored "don't keep" line outliving its rule's save.

## Design

### 1. Needs attention says what to look at

Cards gain `findings: list[Finding]`, `Finding(code: str, state, text: str)`: one per reason the card is amber or red, written as what is wrong and what to do, with the runbook section. Needs attention lists findings, not cards, keyed `<card>:<code>` for "since" times (row 115's watcher records findings the same way). Examples:

- Backups: "No restore drill has ever been run. Run one: deploy/nuc-ops.md § B7." / "The last restore drill is N days old (over 90). Run one: § B7." / "Last night's backup failed: <error>. See § B7." / "No NAS copy for N h (over 36)." / "No offsite copy recorded. Take one, then press Offsite copy taken." / "The offsite copy is N days old (over 90)."
- Storage: "Garage reports it isn't healthy." / "Free disk is N% (under 10%)."
- Site: "<Service> is down." / "The last deploy failed (<commit>). See deploy/nuc-ops.md § B-Update." / "The origin certificate expires in N days. Renew it: deploy/cloudflare.md § 4." / the town list's existing notes.
- Scans and AI: "N scans failed in the last 24 h. See the Logs page (worker)." / "N AI drafts failed this month." / "N Google connections dropped in 7 days." / "The model check is N days old." / "The model check warns: <code>: <model>." / "N AI calls this month have no known price: add it to app/services/ai_costs.py."
- People: "N deletes are overdue."
- Local AI: the existing line, as the reason.
- A card that can't be read keeps its note ("Can't read backup-status.json.").

The card's own state stays the worst of its findings (unchanged rules); the card body below is unchanged.

### 2. Log rules

- **Stored** in the app database, table `log_rules` (Alembic): `id`, `action` (`quiet` = don't count, `drop` = don't keep), `contains` (text, 3 to 200 characters, no tab or newline), `service` (one of the Logs page's services, or empty for any), `severities` (subset of the five, empty for any), `note` (why, optional), `created_at`, `created_by`. Matching: the line's message contains the text, case ignored, and service and severity match when set.
- **Admin page** `/log-rules`, linked from the Logs page: the list (action, what it matches, note, lines it matched in the last 24 h), add, edit, delete. Adding shows a preview first: how many stored lines from the last 24 h it matches, and the newest five. Each change is in the audit log. "Add rule from this line" in the side panel opens the form filled with the line's service and its first 80 characters.
- **Don't count** is applied when reading: the error count and Needs attention leave matching lines out; the Logs page shows them with a "known" tag, and a "Hide known" tick (off by default) hides them.
- **Don't keep** goes to the collector: the admin panel writes the drop rules to `rules.tsv` on a volume shared with Fluent Bit (one line per rule: service, severities, text, tab-separated), rewritten on every change and by the watcher every minute (so a lost file heals). The Lua filter rereads it at most once a minute (checked 2026-12-17: Fluent Bit's Lua can `io.open` a mounted file; it has no JSON library, hence TSV) and drops matching lines before they are stored or buffered. Saving a drop rule also deletes the stored lines it matches (the worker, as `pd_log_pruner`), and the nightly prune applies drop rules too. If the file is missing or unreadable, nothing is dropped by rules.
- **Starting rules** (a data migration, editable and deletable like any other): don't keep `nuc:kernel` "[UFW " (firewall); don't keep `nuc:kernel` `profile="who"` and `profile="/usr/sbin/cupsd"` (other programs' AppArmor denials; the profiles seen on the NUC 2026-12-17); don't count `nuc:docker.service` "error unmounting container", "reading from a closed fifo", "is already in progress" (Docker's container teardown).

### 3. Live Logs page

- A small script (`static/logs.js`; the CSP is `default-src 'self'`, so a file, no inline script) fetches `/logs/rows?<the same filters>&after=<newest time shown>` every 10 seconds and puts new rows on top, flashed briefly. A pause button stops it; it stops while the side panel is open or the page is on an older page (`before=`). Without the script the page works as today.
- Severity colours: critical red, error orange, warning amber, info and debug plain. A row's colour is full strength for its first 5 minutes and fades to faint by 24 hours (age buckets as classes, set by the server and updated by the script on each refresh).

### 4. Complete tracebacks and the side panel

- Fluent Bit's `multiline` filter with a custom rule (`pd_python`) on container lines joins a Python traceback (from "Traceback (most recent call last):" through its indented frames, chained "During handling ..." / "The above exception ..." parts, and the final exception line) into one entry, severity error. Checked 2026-12-17 against a real container through the fluentd driver: no duplicate final line (the built-in `python` rule emits one). Structured logs that already carry the traceback inside their JSON are unchanged.
- Clicking a row opens a side panel: **Pretty** (the line's JSON as fields, nested values indented, long values wrapped; plain text when the line isn't JSON; plus time, service, severity, stream) and **Raw** (the whole stored record, `tag`, `time`, `data`, as formatted JSON). Built with text nodes only, never HTML from the line. Buttons: copy, and "Add rule from this line".

## Verification

- Unit: findings for every card rule above; the rules matcher (case, service, severities); TSV written and parsed (Lua test with the pinned image: a drop rule drops, a missing file drops nothing, a rule added later takes effect after the reread); the multiline rule (a real container through the fluentd driver, chained exception, the lines around it untouched).
- Integration: the rules page (add with preview, edit, delete, audit, CSRF, validation), "known" tags and the count without quiet lines, drop rules deleting stored lines, `/logs/rows` with `after`, the side panel's data escaped.
- On the NUC: firewall and the two AppArmor profiles no longer arrive; Needs attention reads "Backups: No restore drill has ever been run ..."; a test traceback arrives as one entry; the page refreshes and fades.

## Left to the builder

Exact colours and fade steps; the side panel's layout; how the rules file is mounted (a named volume shared by admin and logs); batch sizes for deleting matching lines.

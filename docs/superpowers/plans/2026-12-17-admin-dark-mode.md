# Row 118: admin dark mode Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The admin panel shows light or dark by the signed-in admin's account appearance setting (shared with the main site), with a System / Light / Dark switch in its header.

**Architecture:** `page()` puts `data-theme` on `<html>` from `admin.user.theme`. `admin.css` moves every colour into variables with a dark set. A no-script form posts to `POST /theme`, which saves `users.theme`.

**Tech Stack:** FastAPI + Jinja2 (admin app), plain CSS, pytest.

**Spec:** `docs/superpowers/specs/2026-12-17-admin-dark-mode-design.md`

## Global Constraints

- Values: exactly `system`, `light`, `dark` (`ck_users_theme`). Any other value → **400**, nothing saved.
- `system` → no `data-theme` attribute (CSS follows `prefers-color-scheme`). Signed-out pages never carry one.
- No inline `<style>`, no `style=` attributes, no script: the CSP stays `default-src 'self'`.
- CSRF checked on `POST /theme` (`check_csrf`, 403 without it). Redirect back with `safe_next(next)`.
- Not audited (the admin's own preference).
- The severity word stays visible on Logs rows in both themes (colour is never the only sign).

## Review Focus

1. **A `next` pointing off-site** (`//evil`, `https://…`): goes to `/`. Test in Task 1.
2. **Theme changed on the main site while an admin page is open:** the next admin page load shows it (read per request, not cached in the session). Test in Task 1.
3. **Device dark, account `light`:** light wins. Covered by the CSS rule `:root:not([data-theme="light"])` inside the media query; checked by the CSS test in Task 2.
4. **The Logs side panel and raw block in dark:** readable (no white `#fff`/`#f6f6f6` left). Covered by Task 2's "no colour outside the variable blocks" test.
5. **A deleted-pending admin posting /theme:** `require_admin` refuses as for every route (existing behaviour; no new test).

---

### Task 1: theme on the page, and the switch

**Files:**
- Modify: `apps/api/app/admin/guards.py` (`page()`), `apps/api/app/admin/pages.py` (new route), `apps/api/app/admin/templates/base.html`
- Test: create `apps/api/tests/integration/test_admin_theme.py`

**Interfaces:**
- Produces:
  - the template context keys `theme_attr: str | None` (`"light"`, `"dark"` or None) and `theme: str` (the admin's setting), plus `request_path: str` for the switch's `next`;
  - `POST /theme` with form fields `csrf`, `theme`, `next`.

- [ ] **Step 1: Failing tests** in `test_admin_theme.py`, using `admin_client`, `make_admin`, `admin_sign_in`:
  - `test_dark_admin_page_has_dark_attribute`: an admin with `theme="dark"` gets `<html lang="en" data-theme="dark">` on `/`.
  - `test_light_admin_page_has_light_attribute`.
  - `test_system_admin_page_has_no_attribute`: no `data-theme=` in the page.
  - `test_login_page_has_no_attribute`.
  - `test_switch_saves_and_returns`: POST `/theme` `theme=dark, next=/logs` → 303 to `/logs`; the DB row has `dark`; GET `/logs` has `data-theme="dark"`.
  - `test_switch_bad_value_400_and_unchanged`: `theme=purple` → 400; the row is still `system`.
  - `test_switch_without_csrf_403`.
  - `test_switch_offsite_next_goes_home`: `next=//evil.example` → `Location: /`.
  - `test_main_site_change_shows_on_next_load`: set `users.theme='dark'` straight in the DB after sign-in → the next GET `/` has `data-theme="dark"`.
  - `test_switch_marks_current_choice`: as a `light` admin, the page has the Light button with `aria-pressed="true"`, and System/Dark with `"false"`.
- [ ] **Step 2: Run, see them fail.** `cd apps/api && .venv/bin/pytest tests/integration/test_admin_theme.py -q`. Expected: assertion failures, and a 404/405 on `/theme`.
- [ ] **Step 3: Implement.**
  - `page()`, when `admin` is given, sets `theme` and `theme_attr` (None for `system`), and `request_path = request.url.path` (query string kept if present).
  - `base.html`: `<html lang="en"{% if theme_attr %} data-theme="{{ theme_attr }}"{% endif %}>`. When signed in, add a `<form class="inline theme-switch" method="post" action="/theme">` with `csrf` and `next` hidden fields and three `<button name="theme" value="…" aria-pressed="…">` labelled System, Light and Dark, placed before Sign out.
  - Route `set_theme` in `pages.py`, beside `set_llm_gateway`: `check_csrf`, validate the value (400 otherwise), `admin.user.theme = theme`, commit, `redirect(safe_next(next))`.
- [ ] **Step 4: Run again: pass**, plus `tests/integration/test_admin_signin.py tests/integration/test_admin_home.py -q`.
- [ ] **Step 5: Commit** `feat(admin): follow the account's appearance setting, with a switch (row 118)`.

### Task 2: colours as variables, with a dark set

**Files:**
- Modify: `apps/api/app/admin/static/admin.css`
- Test: add to `apps/api/tests/unit/test_admin_css.py` (create)

**Interfaces:** none consumed beyond Task 1's `data-theme` values.

- [ ] **Step 1: Failing tests** in `test_admin_css.py` (they read the file as text):
  - `test_no_colour_outside_variable_blocks`: strip the `:root { … }`, `:root[data-theme="dark"] { … }` and `@media (prefers-color-scheme: dark) { … }` blocks. What's left contains no `#[0-9a-fA-F]{3,8}\b`, no `rgb(`/`rgba(` with digits, and no colour keyword (`white`, `black`). `transparent` and `rgba(var(` are allowed.
  - `test_dark_set_defines_every_light_variable`: the set of `--name:` in the dark block equals the set in `:root`'s light block, and the media-query block equals the dark block's set.
  - `test_light_wins_over_dark_device`: the media-query selector is exactly `:root:not([data-theme="light"])`.
  - `test_color_scheme_follows`: `color-scheme: light` in `:root` and `color-scheme: dark` in both dark blocks.
- [ ] **Step 2: Run, see them fail.** `.venv/bin/pytest tests/unit/test_admin_css.py -q`.
- [ ] **Step 3: Implement.**
  - Variables: `--bg`, `--surface`, `--text`, `--text-muted`, `--border`, `--border-soft`, `--ok`, `--warning`, `--problem`, `--accent` (outline), `--code-bg`, `--shadow`, `--sev-critical`, `--sev-error`, `--sev-warning` (the RGB triples for tints), `--sev-critical-text`, `--sev-error-text`, `--sev-warning-text`, `--known-border`.
  - The light values are today's exact colours. The dark values follow the main site's dark palette (`apps/web/src/app/globals.css`: bg `#121214`, surface `#1c1c1f`, border `#3a3a40`, text `#ececec`, muted `#a8a8ad`, accent `#8ab4ff`, problem `#f87171`, ok `#4ade80`, warning `#fcd34d`).
  - Severity tints: the same hues, brighter in dark; the `--a` alphas stay.
  - `body` gets `background: var(--bg)`, and links get `color: var(--accent)`.
  - The dark block is written twice (attribute, and media query). A comment says to keep them in step; the second test enforces it.
- [ ] **Step 4: Run again: pass**, plus the admin tests (`-k admin`).
- [ ] **Step 5: Commit** `feat(admin): every colour in one place, with a dark set (row 118)`.

### Task 3: check by eye, docs, full checks, PR

- [ ] **Step 1:** On the dev stack (`make up`, admin at `:8081`), signed in as a dev admin, view each page in Light, Dark and System (device dark), at phone (390 px) and desktop widths:
  - Home, Users, Diaries, Entries, AI costs, Mailbox and a message, Logs with its side panel open and a severity row, Log rules, a new form, a delete confirm, and Sign-in (signed out, device dark).
  - Note anything unreadable, then fix it in Task 2's variables. Then switch on the admin panel, and confirm the main site (`:3000`) shows the same theme on its next load.
- [ ] **Step 2:** Docs, then commit (`docs(admin): row 118`): `deploy/nuc-ops.md` § B-Admin, one line on the switch and that it is shared with the main site; tracker row 118 built; tracker rows 96 and 39 noted "Andrew's Claude Design pass (2026-12-17)".
- [ ] **Step 3:** `make test-all`, then the dev-stack check, then one fresh whole-branch review, then fixes, then PR → CI → merge → deploy (backup first). Then check on the NUC: the admin panel follows the setting, and the switch works.

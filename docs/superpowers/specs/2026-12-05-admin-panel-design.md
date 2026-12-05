# Admin panel, home network only (tracker row 62)

Andrew agreed the decisions below in conversation on 2026-12-05. Lines marked *(my call)* are mine and are listed for him to check.

## Why

Two things, in Andrew's words: "admin.sh and checking on various metrics that won't be easily covered by APMs (e.g. backups)".

- **`admin.sh` from a browser.** Today every admin job means ssh to the NUC, `sudo ./scripts/admin.sh …` (`scripts/ADMIN_CLI.md`).
- **Health a monitoring tool won't show.** The nightly backup reports only to `/var/log/perfect-day/backup-status.json`, which nobody reads unless they ssh in (`deploy/nuc.md`: "There is no alert yet; an admin panel card is tracker row 62"). The same goes for storage, the origin certificate's expiry (row 44) and the weekly model check, which only logs.

**The core goal** (`design/00-vision.md`): the panel serves point 3, "private and deliberate", indirectly: a family's photos and entries are only as safe as the backups. A backup that silently fails for a month is the failure this panel exists to catch. It costs nothing to the parent; it is for the operator alone.

## Goals

1. Everything `admin.sh` does, from a browser on the home network.
2. One page that answers "is everything all right?": backups, storage, site, scans and AI, people.
3. The most dangerous page in the system stays apart from the public site.

## Non-goals

- **Reaching it from outside the house.** Home network only for now (Andrew, 2026-12-05). Follow-up row 86 adds HTTPS and Cloudflare Zero Trust.
- **HTTPS.** Plain HTTP for now (Andrew, 2026-12-05: "Let's do plain for now"). Also row 86.
- **Alerts.** The panel shows; it does not push, email or text. (The app sends no email yet, row 49.)
- **Looking like the app.** Plain server-made pages are fine.
- **A general database browser.** Only the actions below.

## Anti-goals (a failure even if it works)

- Any admin page or action reachable from the internet.
- An action that skips the app's own delete code. A hard delete must still remove stored photos and the avatar and revoke Google access (`apps/api/app/workers/hard_delete.py`), the same as `admin.sh` today.
- Showing a child's photos, entry text or places. Lists show emails, plans, counts, diary names and entry titles and dates. That is what `admin.sh` shows today, and no more.
- Giving the panel the Docker socket. That would be root on the NUC.
- Slowing the NUC down. The cards run counts and small reads, never a full listing of the photo store.

## Approaches

| | Approach | Trade-off |
|---|---|---|
| A | `/admin` pages in the existing web app and `/v1/admin` endpoints in the API, reachable only through the home-only address; Caddy refuses those paths on the public names | Reuses sign-in, look and the existing `get_current_admin` check. But admin code ships in the public site and API; one wrong Caddy rule exposes deletes; and the public API container would need the NUC's backup file and disk mounted. |
| **B (chosen)** | **A separate admin service: its own container from the API's image (as the worker and beat are), plain server-made pages, reached only on the home network** | Nothing admin in the public site or API. Only this container gets the read-only mounts. Exposing it later means one name in front of one service. Costs one more small process and plainer pages. |
| — | Ready-made database admin tools (dropped) | They delete rows directly, skipping the app's delete code (stored photos, Google revoke). |

Andrew chose B (2026-12-05: "yeah B is a great idea").

## How it is reached

- **Address:** `http://<the NUC's home-network address>:8081`. Plain HTTP.
- **Path:** Caddy (the `edge` service) gets a second site block, `:8081`, which proxies to the admin service. `docker-compose.yml` publishes `8081:8081` on `edge`. *(My call: through Caddy rather than publishing the admin container directly, so the log redaction applies and row 86's HTTPS goes in one place.)*
- **Not on the internet:** FortiGate forwards only WAN:443 to NUC:80 (`deploy/nuc.md`), and no public name points at 8081. No Cloudflare or FortiGate change: Andrew's PC is on the same home subnet as the NUC (checked 2026-12-05), so it reaches the NUC directly, not through the FortiGate. *(Assumed: his phone uses the same Wi-Fi; the Verify step proves it.)* Docker-published ports bypass the NUC's ufw, so 8081 is reachable from anything on that subnet. That is why sign-in is still required.
- **A second lock** *(my call)*: the admin service answers only requests whose address is inside `ADMIN_ALLOWED_NETWORKS`. That setting defaults to the NUC's own subnet, which `40-update.sh` works out from its default route and adds through `envfile.py ensure`. Even inside that subnet, it refuses `FORTIGATE_LAN_IP`. The reason: policy 35 has `set nat enable`, so anything the FortiGate forwards arrives from that private address. On the `:8081` listener, Caddy trusts no forwarded-address header. It is a per-listener `servers :8081` block with no `trusted_proxies`, so a sent `CF-Connecting-IP` or `X-Forwarded-For` is ignored, and Caddy passes the connection's own address. A later routing mistake then fails closed. Row 86 changes this when Cloudflare Access is in front.
- On the NUC, the admin container publishes no port of its own and is not in the public Caddy blocks. In the dev stack, where Caddy doesn't run (it is in the `nuc` profile), the admin service publishes `127.0.0.1:8081` itself.

## Sign-in

- **Who:** only accounts with `users.is_admin = true` (the column exists; nothing uses it yet; production had no admin account on 2026-12-05). Password sign-in only: Google sign-in can't redirect to a plain home-network address.
- **A dedicated admin account** *(my call)*.
  - A new CLI command, `admin.sh users make-admin --email <e>`, **creates a new account** with `is_admin` set. It refuses an email that already has an account, so it never changes a family account's password.
  - It asks for the password twice, through a prompt that is not echoed, so the password never goes on the command line or into shell history. It refuses passwords shorter than 12 characters.
  - Today's `users create --admin --password …` stays.
  - The panel's own "create user" has no admin option. New admins are made only from the CLI on the NUC.
- **Admin accounts can't use the public site** *(my call)*. The public password sign-in, Google sign-in and token refresh refuse an account with `is_admin`, with the same answer as a wrong password. The panel password then can't be guessed through the public API, and a stolen public session can never be an admin's.
- **Session:** a random token in a cookie (`HttpOnly`, `SameSite=Strict`, not `Secure` because the page is plain HTTP), stored server-side in Redis. It ends after 30 minutes idle or 8 hours in total, and on sign-out *(my call)*. Every form carries a CSRF token.
- **Asking again:** a hard delete, a soft delete and a plan change ask for the password again if it was last entered more than 15 minutes ago *(my call, the same 15 minutes as `require_reauth`)*.
- **Too many tries:** 5 failed sign-ins from one address in 15 minutes lock that address out for 15 minutes *(my call)*.
- **Audit:** every action is written to the existing `audit_log` table, with action names starting `admin.`: who (`user_id`, the admin), what, the target's type and ID, and when. `metadata` never holds an email address or a name. The home page shows the last 20.

## What it shows (the home page)

Each card shows a state (**ok**, **warning** or **problem**) and the time its data is from. A card whose source can't be read says so and shows **problem**. It never shows a blank.

**Backups**
- Last night's result and its error, if any; last local and NAS success; sizes. All of this comes from `backup-status.json`, mounted read-only into the admin container only.
- Nights held on the NAS: a new `nas_nights` field that `backup_write_status` (`scripts/nuc/lib/backup.sh`) writes after pruning.
- Last restore drill: a new `drill-status.json` that `scripts/nuc/drill.sh` writes (time, night tested, result), mounted the same way.
- **Offsite copy taken** button: records today's date (an `admin_status` row) and shows how long ago it was.
- **Problem:** no NAS success in 36 hours, or result `failed`. **Warning:** `warning`, no drill in 90 days, or no offsite copy in 90 days *(my call on the numbers)*.

**Storage**
- Garage's health, the photo bucket's object count and size, and the free space on its disk. These come from Garage's admin API. That means enabling `[admin]` in `deploy/garage/garage.toml` on port 3903, inside the compose network only, with a generated `GARAGE_ADMIN_TOKEN` that `40-update.sh` adds through `envfile.py ensure`. The builder confirms the v2.5 endpoint names and fields against Garage's admin API reference.
- **Problem:** unhealthy, or free disk under 10%. **Warning:** under 20%.

**Site**
- Version deployed and when: `40-update.sh` writes `deploy-status.json` (commit, time, result) to `/var/log/perfect-day/`, mounted read-only.
- Services up, without the Docker socket:
  - API: its `/readyz`.
  - Web: a GET of `/`.
  - Worker: a Celery ping.
  - Beat: a heartbeat task that beat schedules every 5 minutes, writing a Redis key; stale after 15 minutes.
- Days until the Cloudflare origin certificate expires. The NUC can't fetch the certificate itself: the FortiGate presents it, and only to Cloudflare (row 40). So the date is a setting, `ORIGIN_CERT_NOT_AFTER=2027-11-16`, updated at renewal (`deploy/cloudflare.md` gains that step). **Warning** under 60 days, **problem** under 14. Row 44's calendar reminder stays.

**Scans and AI**
- Failed and partial scans in the last 24 hours (`scan_runs`).
- Google connections that dropped (`oauth_tokens.revoked_at`) in the last 7 days.
- AI drafts this month, made and failed (`llm_generations`).
- The weekly model check's last result. `model_check` today only logs, so it also writes its result to an `admin_status` row.

**People**
- Accounts by plan, new sign-ups in the last 7 and 30 days, and accounts waiting to be deleted (`deletion_state` "pending").
- **Overdue deletes** *(my call; handed to row 62 by PR #91's deferred minors)*: users and diaries whose `hard_delete_after` passed more than 2 hours ago but are still there. The hourly job retries a failing hard delete forever and tells no one, and an overdue delete means a family's photos are still stored after they asked for them to go. Any overdue delete is a **problem**.
- Admin and smoke-test accounts are left out of the counts.

## What it does (the actions)

`admin.sh`'s documented commands (`scripts/ADMIN_CLI.md`). *(My call: the undocumented `photos` group in `manage.py` (export, import, digest, missing, verify) stays CLI-only. It moves whole archives or lists the whole store.)*

- **Users:** list, create, change plan, soft delete, hard delete, delete every smoke-test account.
- **Diaries:** list for a user, create, soft delete, hard delete.
- **Entries:** list in a diary (titles and dates, deleted ones marked), create a draft, soft delete, hard delete.

**Deletes:**
- A delete page first shows what will go: for a user, their diaries, entry count and photo count.
- A hard delete then needs the target's email (or the diary's name) typed in, in place of the CLI's `yes`.
- Hard deletes run the app's own `hard_delete_user` and `hard_delete_diary`, as `admin.sh` does through `_run_app_hard_delete`.

**Smoke-test purge** *(my call)*. `users purge-smoke` deletes rows directly today, which skips the photo scrub and the Google revoke. That is safe only because smoke accounts never upload a photo or connect Google: `scripts/smoke-test.sh` only fetches the Google authorize URL. To keep it safe if that ever changes, the shared purge sends a smoke account through `hard_delete_user_now` when it has any photo, avatar or Google token, and deletes the rest directly, as today. The deploy's unattended purge stays as fast as it is now.

**One copy of the logic** *(my call)*. The logic that sits in `scripts/manage.py` today moves into `apps/api/app/services/admin_ops.py`, and the CLI and the panel both call it. That covers the soft-delete cascade, the plan change, the smoke-account purge, diary creation with its `scan_job` row, and creating an entry. Otherwise the two would drift. The CLI keeps its commands and output.

## How it is built

- **Code:** `apps/api/app/admin/` (app, routes, templates), run as `uvicorn app.admin.main:app --port 8001` with one worker. A new `admin` compose service uses the API's image, so the image builds once.
- **Pages:** Jinja2 templates, server-made, with no JavaScript needed. Jinja2 is a new dependency, maintained by Pallets for years. It goes through `make lock`.
- **Database:** one migration adds one table, `admin_status` (key, value jsonb, updated at). It holds the offsite date and the model check result. The audit uses the existing `audit_log`.
- **Status files:**
  - The three status files go in a new folder, `/var/log/perfect-day/status/`. That's `backup-status.json` (moved there, with a symlink left at the old path for the docs and anyone reading it), `drill-status.json` and `deploy-status.json`.
  - The folder, not the single files, is mounted read-only into the `admin` service only. Two reasons: `backup_write_status` replaces its file with `mv`, which a single-file mount would never see, and a missing single file would make Docker create a folder in its place.
  - The other logs in `/var/log/perfect-day/` (`backup.log`, deploy logs) are not mounted.
  - The files are root-only (0600), and the container runs as root, so it can read them. Row 46 (non-root containers) must then make them readable by the admin container alone; noted on row 46.
- **Dev:** the service runs in the dev stack too, on `localhost:8081`. When the status files are missing, the cards say so.
- **Deploy:** `40-update.sh`'s smoke test also checks that `:8081` answers its sign-in page from the NUC. Memory is measured on the NUC after deploy and noted in the PR (3.7 GB was available on 2026-12-05).

## What changes outside the app

- `docker-compose.yml`: the `admin` service (and its dev port); `edge` publishes 8081 (free on the NUC, checked 2026-12-05); Garage admin settings.
- `deploy/caddy/Caddyfile.tmpl`: the `:8081` block and its own `servers :8081` options, with the same log redaction.
- `apps/api/app/routers/v1/auth.py` (and the Google callback): refuse admin accounts.
- `deploy/garage/garage.toml`: `[admin]`.
- `scripts/nuc/lib/backup.sh` (`nas_nights`), `scripts/nuc/drill.sh` (`drill-status.json`), `scripts/nuc/40-update.sh` (`deploy-status.json`, the new settings, the smoke check).
- `scripts/manage.py`: calls `admin_ops`; new `users make-admin`; the purge-smoke guard.
- `scripts/nuc/lib/backup.sh`, `scripts/nuc/tests/backup.test.sh` and the docs that name `backup-status.json`: the new folder.
- Docs: `scripts/ADMIN_CLI.md`, `deploy/nuc-ops.md` (how to reach the panel and make the admin account), `deploy/cloudflare.md` (update `ORIGIN_CERT_NOT_AFTER` on renewal).

## Verify

- From a phone on the home Wi-Fi, `http://<NUC address>:8081` shows the sign-in page. From mobile data, neither the public names nor the NUC's public address show it.
- A non-admin account can't sign in to the panel, and the admin account can't sign in to the public site. 5 wrong passwords lock the address for 15 minutes.
- A request from outside `ADMIN_ALLOWED_NETWORKS`, or from the FortiGate's address, gets 403. A request that sends a home-network address in `X-Forwarded-For` or `CF-Connecting-IP` from outside is still refused.
- A user whose `hard_delete_after` is 3 hours past shows under Overdue deletes.
- Every card shows real data on the NUC. Renaming `backup-status.json` makes the Backups card say **problem**, not blank.
- A hard delete of a throwaway account from the panel removes its photos from Garage and its Google grant, the same as `admin.sh users delete --hard`, and appears in the audit list.
- `admin.sh` still works, with the same output, for every command.
- The public site and API have no `/admin` route.

## Left to the builder

- Page layout and wording, within the above.
- Garage's v2.5 admin endpoint names and fields.
- How the Celery ping and the beat heartbeat are written.
- Test layout: integration tests with testcontainers, like the API's.

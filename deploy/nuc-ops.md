# NUC Ops Runbook

Operational runbook for deploying, updating, rebuilding, and recovering the Perfect Day stack on the home-lab Intel NUC.

This document is the **runbook** — step-by-step commands you run to take action. For the underlying hardware/edge/storage architecture and design rationale, see [`deploy/nuc.md`](nuc.md). For Cloudflare-specific configuration, see [`deploy/cloudflare.md`](cloudflare.md).

**Audience:** the operator (you) installing or maintaining the NUC. Assumes shell access to the NUC and a workstation with `ssh` and a password manager.

---

## Quick reference

| Situation | Section |
|---|---|
| First-time setup, new NUC | [Phase A](#phase-a--third-party-account-setup) → [Phase B](#phase-b--nuc-deployment) in order |
| Push new code already on `main` | [B-Update — routine update](#b-update--routine-update) |
| State got messy, need clean rebuild | [B3.5 — Full reinstall](#b35--full-reinstall-when-incremental-cleanup-is-not-working) |
| Bad deploy, need to revert | [B-Rollback](#b-rollback) |
| Nightly backup failing, restore, or drill | [B7 — Backups](#b7--backups) |
| Photo storage (Garage), and how it moved from MinIO | [B-Storage](#b-storage--photo-storage-garage-and-how-it-moved) |
| Local AI gateway (laptop first, then Claude): set up, switch, remove | [B-LocalAI](#b-localai--the-local-ai-gateway-row-28) |
| Email (Resend): set or change the key, check it sends | [B-Email](#b-email--sending-email-through-resend-row-127) |
| Performance data (Grafana Cloud): set up, check, turn off, memory | [B-Telemetry](#b-telemetry--performance-data-to-grafana-cloud-row-81) |
| Web firewall (CrowdSec): read it, turn it off, rules out of date | [B-Firewall](#b-firewall--the-web-firewall-crowdsec-row-161) |
| Validate prod after deploy | [B8 — Validate production deployment](#b8--validate-production-deployment) |

---

## Dependency map

Several steps unlock others. Do not skip ahead.

```
A1 (Cloudflare account + NS delegation)
  └─ A2 (DNS A records + DDNS token)
       └─ B4 (DDNS updater running)
            └─ B5 (FortiGate Origin Cert install)  ← requires DNS resolving + CF proxy ON
                 └─ B6 (add prod Google OAuth redirect URI)

A3 (Google Cloud project + OAuth creds)
  └─ B2 (secrets on NUC — needs GOOGLE_CLIENT_ID + GOOGLE_CLIENT_SECRET)
       └─ B6 (add prod redirect URI)

A4 (Resend sending-only key) — not asked at B2; set it before the first deploy that sends email (B-Email)

A5 (Anthropic API key)
  └─ B2 (secrets on NUC — needs ANTHROPIC_API_KEY)

B1 (NUC bootstrap) → B1.5 (deploy key) → B2 (secrets) → B3 (first deploy)
                                                          → B4 + B5 → B6 → B7 (backups) → B8 (smoke test)
```

---

## Phase A — Third-party account setup

Do these first. They unlock everything in Phase B. All API keys are stored only in your password manager and on the NUC at `/etc/perfect-day/app.env` (mode 640, owner `root:docker`, so Compose can read it).

### A1 — Cloudflare: hand over `andrewlass.com` and create DNS records

Cloudflare becomes the authoritative DNS for `andrewlass.com`. GoDaddy stays as the registrar (where you pay for the domain) but stops serving DNS.

1. Create a free account at [cloudflare.com](https://cloudflare.com) if you don't have one.
2. In Cloudflare, click **Add a site** → type `andrewlass.com` → choose **Free plan**.
   - Cloudflare will scan your existing GoDaddy DNS records and import them automatically.
   - Review the imported records — keep anything already there (email MX records, etc.).
   - Cloudflare will give you two nameserver hostnames, e.g. `adam.ns.cloudflare.com` and `beth.ns.cloudflare.com`.
3. Log in to GoDaddy → **My Products** → **andrewlass.com** → **DNS** → **Nameservers** → **Change** → **Enter my own nameservers**.
   - Replace GoDaddy's default nameservers with the two Cloudflare nameservers from step 2.
   - Save. GoDaddy no longer serves DNS for this domain.
4. Wait for propagation (usually 5–30 min, up to a few hours). Verify:
   ```bash
   dig NS andrewlass.com
   # Expect: Cloudflare's nameservers
   ```

### A2 — Cloudflare: create app DNS records and DDNS token

1. In Cloudflare → **DNS** for `andrewlass.com`, add three A records:
   ```
   Type: A   Name: perfectday         Value: <YOUR_NUC_WAN_IP>   Proxy: ON   TTL: Auto
   Type: A   Name: perfectday-api     Value: <YOUR_NUC_WAN_IP>   Proxy: ON   TTL: Auto
   Type: A   Name: perfectday-media   Value: <YOUR_NUC_WAN_IP>   Proxy: ON   TTL: Auto
   ```
   To find your NUC WAN IP: `curl https://api.ipify.org` (run from the NUC or any home device).

   Every name has exactly one label before `andrewlass.com`: Cloudflare's free Universal SSL does not cover deeper names (P-9). Proxy must be **ON** (orange cloud): Cloudflare handles the public-facing TLS; FortiGate uses a Cloudflare Origin Certificate for the CF↔origin hop. See [`deploy/cloudflare.md`](cloudflare.md) and [`deploy/nuc.md` § FortiGate Virtual Server setup](nuc.md#fortigate-virtual-server-setup).

2. Create a scoped API token for DDNS updates:
   - Cloudflare → **My Profile** → **API Tokens** → **Create Token**
   - Use template **Edit zone DNS**
   - Under **Zone Resources** → select `andrewlass.com` only
   - **Continue to summary** → **Create Token**
   - **Save this token** — you will not see it again. Store in your password manager.

3. Verify DNS resolves:
   ```bash
   dig +short perfectday.andrewlass.com
   # Expect: your NUC WAN IP (or Cloudflare anycast IPs once Proxy is ON)
   ```

### A3 — Google Cloud: create a project and OAuth credentials

Follow [`docs/local-dev.md` § Google Cloud](../docs/local-dev.md#google-cloud--project-strategy). One project (today `perfect-day-dev-514922`, in Andrew's Google account since 2026-11-16) has two Web clients: `Perfect Day local` and `Perfect Day NUC`. Enable the **Google Calendar API** and the **Google Photos Picker API**, add the scopes and your test users, then download each client's JSON from **Google Auth platform → Clients**. The NUC client's file is what [B-Config](#b-config--change-an-existing-nucs-config) reads. Keep both files in your password manager, not in Downloads. **Production is moving to a Google project of its own** (row 35, decided 2026-12-14): [`google-production-project.md`](google-production-project.md). Until that is done, this paragraph describes production.

### A4 — Resend: email (row 127)

Perfect Day sends email (confirm your email, password reset, the weekly round-up) through Resend, from `no-reply@perfectday.andrewlass.com`. The account and the domain `perfectday.andrewlass.com` were set up on 2026-12-20 (verified; tracker row 127). Make the app's key and set it **before** the first deploy of this release: [B-Email § First deploy of this release](#first-deploy-of-this-release-row-127). Without a key the app sends nothing; in production the emails wait as pending until a key is set.

SendGrid is no longer used: the app never sent through it, and `40-update.sh` removes `SENDGRID_API_KEY` from `app.env`. Revoke the old key in SendGrid ([B-Email § Revoke the old SendGrid key](#revoke-the-old-sendgrid-key)).

### A5 — Anthropic: get API key

1. Go to [console.anthropic.com](https://console.anthropic.com).
2. **API Keys** → **Create Key** → name it `perfect-day-poc`.
3. Copy and store in password manager.
4. Add billing/credits if prompted (pay-as-you-go; PoC usage will be minimal).

---

## Phase B — NUC deployment

### B1 — Bootstrap the NUC server (run once)

```bash
ssh andrew@<NUC_IP>
git clone git@github.com:bdsys/perfect-day.git ~/perfect-day
cd ~/perfect-day
sudo ./scripts/nuc/00-bootstrap.sh
sudo ./scripts/nuc/05-watchdog.sh   # restart after a hang (§ B-Watchdog)
```

Installs Docker, UFW firewall, fail2ban; creates the `perfectday` service user and `/opt/perfect-day/`. Adds `andrew` to the `docker` group (re-login required).

### B1.5 — Set up GitHub deploy key for git clone

```bash
sudo ssh-keygen -t ed25519 -C "perfect-day-nuc-deploy" -f /root/.ssh/id_ed25519 -N ""
sudo cat /root/.ssh/id_ed25519.pub
```

Add the printed public key to GitHub: repo → **Settings** → **Deploy keys** → **Add deploy key** (read-only).

Verify: `sudo ssh -T git@github.com` → should print `Hi bdsys/perfect-day! You've successfully authenticated...`

### B2 — Provision secrets on NUC

```bash
cd ~/perfect-day
sudo ./scripts/nuc/10-secrets.sh
```

The script will prompt for:
- `ANTHROPIC_API_KEY` — from [A5](#a5--anthropic-get-api-key)
- `GOOGLE_CLIENT_ID` — from [A3](#a3--google-cloud-create-a-project-and-oauth-credentials)
- `GOOGLE_CLIENT_SECRET` — from [A3](#a3--google-cloud-create-a-project-and-oauth-credentials)
- `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ZONE_ID` — from [A2](#a2--cloudflare-create-app-dns-records-and-ddns-token) (optional, for DDNS sidecar)
- `FORTIGATE_LAN_IP` — the FortiGate's own address on the NUC's LAN: the address Cloudflare's traffic arrives from, which is the NUC's default gateway (`ip route show default`). Not the NUC's address. The Caddy edge trusts `CF-Connecting-IP` only from this address, and passes the visitor's address to the API, whose rate limits key on it (tracker row 71). A wrong value makes every visitor look like the FortiGate, so one person can use up everyone's login attempts; `render-caddyfile.sh` warns at each deploy if it isn't the default gateway. Change it with `sudo python3 scripts/nuc/lib/envfile.py set /etc/perfect-day/app.env FORTIGATE_LAN_IP <address>`, then deploy. It must follow the NUC whenever it moves to another network or port (2026-12-15: from Wi-Fi to the Ethernet port, on another FortiGate network). Keep only one link up on the NUC: with two links on two networks, replies to home devices leave by the link that is directly on their network, not the one the request came in on, and never arrive (the admin panel hung until Wi-Fi was turned off). Leave empty for local dev (falls back to RFC1918 `private_ranges`).

Auto-generates all crypto keys. Output: `/etc/perfect-day/app.env` (mode 640, `root:docker`). The Resend key is not asked for: `RESEND_API_KEY` starts empty (nothing is sent) and is set with [B-Email](#b-email--sending-email-through-resend-row-127).

> **⚠️ Back up `/etc/perfect-day/app.env` to your password manager immediately after this step.** If the disk dies without a backup, all encrypted OAuth tokens become permanently unreadable.

### B3 — First deploy

```bash
cd ~/perfect-day
sudo ./scripts/nuc/20-deploy.sh
```

Clones the repo, renders `Caddyfile` from `Caddyfile.tmpl`, runs migrations, starts all services. Garage creates the `photos` bucket itself on first start. `curl -s localhost/readyz` (or the public URL) should show `"storage": "ok"`; if not, `sudo docker compose --profile nuc logs --tail=50 garage`.

If you have re-run `10-secrets.sh` (which regenerates `POSTGRES_PASSWORD`), you must wipe the Postgres volume first — otherwise the new password won't match what the DB was initialized with:

```bash
sudo ./scripts/nuc/20-deploy.sh --clean
```

`--clean` wipes all `perfect-day_*` Docker volumes across both `--profile nuc` and `--profile dev` (so pgadmin containers from stray dev invocations don't block the volume wipe). The wipe runs after `git pull` so compose sees the current YAML before stopping services.

### B3.5 — Full reinstall (when incremental cleanup is not working)

When iterative fixes fail, do a full nuke and rebuild from scratch. This is the preferred approach for any "state got messy" situation — it is deterministic and takes about 5 minutes.

```bash
# 1. Full nuke (stops systemd, all containers, all volumes, removes secrets + repo):
sudo ./scripts/nuc/99-teardown.sh --yes
```

Run without `--yes` first to see a dry-run summary of what will be destroyed.

After teardown you **must** have your four API keys ready:
- `ANTHROPIC_API_KEY`
- `GOOGLE_CLIENT_ID`
- `GOOGLE_CLIENT_SECRET`
- `RESEND_API_KEY`: `10-secrets.sh` doesn't ask for it, so set it after the deploy with `sudo ./scripts/nuc/15-update-config.sh --resend-key` (hidden prompt; [B-Email](#b-email)). Until then nothing is sent and emails wait.

```bash
# 2. Re-clone + re-provision secrets (will re-prompt for all four API keys + FORTIGATE_LAN_IP):
sudo git clone git@github.com:bdsys/perfect-day.git /opt/perfect-day
cd /opt/perfect-day
sudo ./scripts/nuc/10-secrets.sh

# 3. Deploy (no --clean needed; volumes are already gone):
sudo ./scripts/nuc/20-deploy.sh
```

> **Why this fixes the recurring Postgres auth failure:** there are six independent state sources on the NUC (running containers across two Docker profiles, named volumes, `/etc/perfect-day/app.env`, `/opt/perfect-day` repo, systemd unit). The auth failure happens when `10-secrets.sh` regenerates `POSTGRES_PASSWORD` but the `postgres_data` volume survives — Postgres only reads the password on first init, so the env and on-disk hash drift. `99-teardown.sh` clears all six sources simultaneously so the next deploy starts from a known-clean state.

### B4 — Cloudflare DDNS setup

Your home IP changes occasionally. The `cloudflare-ddns` sidecar container (already in `docker-compose.yml`) keeps the DNS A records current.

**Prerequisites:** API token with `Zone.DNS:Edit` scope and your Zone ID (see [A2](#a2--cloudflare-create-app-dns-records-and-ddns-token) and [`deploy/cloudflare.md`](cloudflare.md) § 2.1).

If you provided the token and zone ID in [B2](#b2--provision-secrets-on-nuc), the DDNS sidecar will start on the next deploy. If you skipped those prompts on a fresh NUC, re-run `10-secrets.sh` before the first deploy. **On a NUC that already has data, never re-run `10-secrets.sh`** (it regenerates `MASTER_SECRET`); write the DDNS config file by hand (see [`deploy/cloudflare.md`](cloudflare.md) § 2.2) and run [B-Config](#b-config--change-an-existing-nucs-config), which also repairs a config file the updater cannot parse.

**Start the updater (if NUC is already deployed):**
```bash
cd /opt/perfect-day
sudo docker compose --profile nuc up -d cloudflare-ddns
```

**Verify:**
```bash
docker compose --profile nuc logs cloudflare-ddns --tail=20
# Expect: updates or "unchanged" for perfectday, perfectday-api, perfectday-media.
# The records are proxied, so `dig` returns Cloudflare's IPs, never the WAN IP. To check the
# origin IP, compare each record's Content in the Cloudflare dashboard with
# `curl -s https://api.ipify.org` on the NUC, and check the orange cloud is still on.
```

### B5 — FortiGate: virtual hosts and TLS certificates

**Requires [A2](#a2--cloudflare-create-app-dns-records-and-ddns-token) (DNS records resolving and Cloudflare proxy ON).**

Follow the procedure in [`deploy/nuc.md` → FortiGate Virtual Server setup](nuc.md#fortigate-virtual-server-setup). It covers:

1. An Origin Certificate for `*.andrewlass.com, andrewlass.com` from a CSR generated on the FortiGate (the one in use expires 2027-11-16)
2. A TCP health check, and a single HTTPS virtual server on WAN:443 with one real server → NUC:80 (Caddy edge)
3. One proxy-mode firewall policy to that virtual server. Restricting it to Cloudflare's IP ranges is still an open item

When complete, verify from off-network:
```bash
curl -sI https://perfectday.andrewlass.com/                 # Expect: the web app (200 or a redirect), not Caddy's "Not Found"
curl -s  https://perfectday-api.andrewlass.com/readyz       # Expect: 200 from FastAPI
dig +short perfectday.andrewlass.com                    # Expect: Cloudflare anycast IPs
```

### B5.5 — Bring up the Caddy edge on the NUC

After [B3](#b3--first-deploy) and [B5](#b5--fortigate-virtual-hosts-and-tls-certificates), start the Caddy edge container if it is not already running:

```bash
cd /opt/perfect-day
docker compose --profile nuc up -d edge
```

Verify Host-header routing from inside the NUC LAN:
```bash
curl -sI -H "Host: perfectday.andrewlass.com" http://<NUC_LAN_IP>:80/
# Expect: the web app (200 or a redirect), not Caddy's "Not Found"

curl -sH "Host: perfectday-api.andrewlass.com" http://<NUC_LAN_IP>:80/healthz
# Expect: {"status":"ok"} from FastAPI
```

See [`deploy/caddy/README.md`](caddy/README.md) for full Caddy edge documentation and local debug workflow.

### B6 — Add production Google OAuth redirect URI

The `Perfect Day NUC` client (Google Auth platform → Clients) must have:

- Authorized JavaScript origin: `https://perfectday.andrewlass.com`
- Authorized redirect URI: `https://perfectday-api.andrewlass.com/v1/integrations/google/callback`

Then put the client into `app.env` with [B-Config](#b-config--change-an-existing-nucs-config).

### B7 — Backups

Nightly encrypted backups of the database, the photos and `/etc/perfect-day/` to the
NAS: `Backups/perfect-day/nightly/` has a folder per night (database and config),
`Backups/perfect-day/photos/` has every photo once, for all nights. How it works and why: [`nuc.md` § Backup](nuc.md#backup).

**Install (once, in your own terminal, not through an assistant; it shows the private key):**

```bash
sudo /opt/perfect-day/scripts/nuc/30-backup.sh
```

Save the private key it prints in the password manager, and `MASTER_SECRET` from
`/etc/perfect-day/app.env` as a second entry. Then type `saved`. Running it again is
safe: an existing key is kept and not shown. It also installs restic, which keeps the photos.

**Run one now, and read the result:**

```bash
sudo systemctl start perfect-day-backup.service      # a few minutes; longer as photos grow
sudo cat /var/log/perfect-day/backup-status.json      # "result": "ok" (a symlink into status/)
sudo tail -n 20 /var/log/perfect-day/backup.log
rsync --list-only rsync://192.168.1.112/Backups/perfect-day/nightly/
systemctl list-timers perfect-day-backup.timer         # next run
```

| `result` | Meaning | What to do |
|---|---|---|
| `ok` | Made, checked, on the NUC and on the NAS | Nothing |
| `nas_failed` | Kept on the NUC, but the NAS copy failed | Check the NAS is up; the next good run copies what's missing |
| `failed` | Nothing new kept, and nothing deleted | Read `error` and `backup.log` |
| `warning` | Made and copied, but **nothing was pruned anywhere** because the clock looked wrong (a date before the newest backup, or more than 35 days after it) | Fix the date and time (`timedatectl`); the next run prunes normally |
| `warning`, and `error` is about the photo store or a photo file | Tonight's backup is complete and copied | See "The photo store" below |

A run stopped part-way (by the 2-hour cap, a reboot or an error) leaves `failed` with "stopped before finishing". Exit 75 in the log means a deploy (or another backup) held the lock. `40-update.sh`
waits up to 30 minutes for a running backup.

**The photo store** (2026-12-24). `/var/backups/perfect-day/photos/` is one
[restic](https://restic.net) repository, copied to the NAS. It holds each photo once and a
snapshot per night, named in that night's `manifest.json`. It opens with the backup key.
Every night reads all of it back, on the server, and compares the NAS's copy with it. If it
can't be used, that night holds every photo in full instead (`photos.tar.age`, as all
nights did before), and `error` says why:

| `error` says | What to do |
|---|---|
| restic is not installed | `sudo /opt/perfect-day/scripts/nuc/30-backup.sh` |
| the photo store has damaged or missing files | Copy the NAS's good files back: `sudo rsync -a --checksum rsync://192.168.1.112/Backups/perfect-day/photos/ /var/backups/perfect-day/photos/`, then run a backup. Check the disk (`sudo smartctl -a /dev/<disk>`). If the NAS's copy is damaged too, take it from the external drive |
| N photo file(s) were damaged on the NAS and have been replaced | Already mended. If it happens again, the NAS's disk is failing |
| the NAS holds a different photo store | Someone else's or an older server's. If its nights matter, move the server's `photos/` away and run a backup: it takes over the NAS's. If not, rename `photos/` on the NAS |
| this server has no photo store and the NAS can't be reached | Bring the NAS back; the next night takes over its store |

Don't leave it: until it is fixed, every night takes the full size of all photos, and
erased photos stay in the store. To look inside:

```bash
sudo sh -c 'RESTIC_PASSWORD=$(grep ^AGE-SECRET-KEY- /etc/perfect-day/backup.key) restic --no-cache -r /var/backups/perfect-day/photos snapshots'
```

**Prove it restores (the drill).** It doesn't touch production; run it after any change
to the backup scripts:

```bash
sudo /opt/perfect-day/scripts/nuc/drill.sh          # newest night on the NAS
sudo /opt/perfect-day/scripts/nuc/drill.sh 2026-11-18
```

It must end with `DRILL PASSED`. It also repeats the deletions made since that night on its
own copy, and rehearses a made-up account, hand-over, photo, comment and changed password
(rows 67, 141); it fails if the
NAS's list is missing, damaged or over 26 hours old. It always removes the `perfect-day-drill` containers
and volumes. It starts postgres and Garage, and nights from before the move to Garage
(2026-11-18) restore unchanged: a restore keeps the live storage address.

The drill (`drill.sh`, and `restore.sh --into`) loads `docker-compose.yml` alone, and so
does the nightly backup's photo export (`pd_compose_local_logs`): those containers keep
their output in Docker's local logs, removed with them, and none of it goes to Fluent
Bit. Before row 119 (2026-12-17) the photo stream filled Docker's log buffer: about 6,000
"Buffer full" errors from docker.service each time, and a false "errors in the last
hour" on the admin home page after every backup and drill.

**A drill that fails on `avatar <user> <row>` (row 94).** A kept profile picture's file is
gone. The app hides such a picture at once and forgets it after 7 days; it happens after a
rollback, when the release before row 94 replaced a picture and deleted its file. On the
NUC, `sudo ./scripts/admin.sh avatars missing` lists them by row id; after checking that
the store is the right one and complete, `sudo ./scripts/admin.sh avatars missing --forget`
removes them. **Never during a storage move or a restore:** a store being filled answers
"no such file" for everything.

**Restore production from a night** (replaces the live database and photos):

```bash
sudo /opt/perfect-day/scripts/nuc/restore.sh 2026-11-18 --from-nas
```

What it does, in order (row 67):

1. Checks that the whole night decrypts, and that there is a list of deletions at least as
   new as the night. Nothing has changed yet.
2. Asks you to type the date, and keeps a safety dump.
3. **Stops the app**, and saves the live list of deletions if the database still works.
4. Replaces the database, migrates it, and puts the night's photos back.
5. Shows, **by name**, what people deleted, handed over or took back since that night. Small
   things (comments, wishes, calendars turned off, entries hidden again, editors made
   view-only; row 141) are counted by kind. Read it, then
   type `apply`. Names go to the screen only, not to the logs.
6. Repeats all of it in one step, signs everyone out, starts the app and runs the smoke test.
7. Erases again what had been erased for good, with its photos.

**People who changed their password since that night** are named in the plan ("must choose a
new one"). Neither their old nor their new password works after the restore. Tell them to use
"Forgot password", or Google if they sign in with it.
**Entries that share themselves (row 169):** the restore sets every rule on "Share automatically"
back to "Ask me to share" and keeps the waiting drafts. Tell owners to choose it again if they want it.

For the next 14 days everyone who was here sees, once per browser, that we went back to that
night's copy.

**If it stops half-way, the app stays off on purpose:** started, it would show deleted
accounts, and the hourly job could erase an account whose owner took the deletion back. The
last lines say what to run. Until it is finished, `40-update.sh`, `50-rollback.sh`, the
nightly backup and the hourly copy of the list refuse, and the Backups card says why.

| It says | Do |
|---|---|
| stopped before "apply" | `sudo ./scripts/nuc/restore.sh <date> --finish` shows the plan again. To leave something as the night had it, add `--keep <id>` (the id is in the plan), once for each. For small things add the kind the plan names, such as `--keep comment`: all of that kind stay |
| half-way, before the night was loaded | Run the same restore again |
| "something erased for good is still here" | Hidden from everyone already. Look at the message (often the photo store), then `--finish` |
| a diary is "held" | It was handed to someone whose account came after that night. Nobody can open it and it isn't deleted. `sudo ./scripts/admin.sh deletions held` lists them; once they have signed up again, `sudo ./scripts/admin.sh deletions give <diary id> <email>` |
| there is no usable list | Bring the NAS back first. If there really is none, `--without-deletion-list`: everything deleted since that night **comes back**, and accounts waiting to be deleted get two more days so their owners can cancel. |

What a restore still brings back, because the list doesn't hold it: text that was edited is as
it was. An entry shared, or a viewer made an editor, after that night is as that night had it:
the list only ever makes something narrower. The whole list of what is and isn't covered:
`docs/superpowers/specs/2026-12-27-restore-gaps-design.md`.

**A restore done by a release from before row 141** (after a rollback) repeats accounts,
diaries, entries, photos, people and links, but not the small things. One from before
migration 0076 leaves entries that were hidden and editors made view-only as that night had
them. Once the newer release
runs again, repeat them from the same lists:

```bash
cd /opt/perfect-day
late() { sudo bash -c 'source scripts/nuc/lib/backup.sh; deletions_stream "${PD_KEY}" "${PD_DELETIONS}" | deletions_cli '"$1"; }
late plan     # shows it and changes nothing
late apply
sudo bash -c 'source scripts/nuc/lib/backup.sh; deletions_cli finish </dev/null'
```

What people changed again since the restore is left alone. The server keeps only the newest 40
lists, so do it within a day, or copy the NAS's `deletions/` there first.

**The list of deletions** (row 67). The app writes a line whenever an account, diary, entry
or photo is deleted, restored, handed over or erased, and when a person, link or invitation is
removed, or something small is deleted or turned off (row 141): random ids, dates and what kind
of thing it was. `perfect-day-deletions.timer` copies
the whole list to a new encrypted file every hour it changed, in
`/var/backups/perfect-day/deletions/` (the newest 40) and `deletions/` on the NAS (all of
them, for good: **never delete these**). The nightly backup makes one too.

```bash
sudo systemctl start perfect-day-deletions.service        # copy now
sudo cat /var/log/perfect-day/status/deletions-status.json # "result": "ok", "records", "last_copy"
systemctl list-timers perfect-day-deletions.timer
```

`nas_failed` keeps the file here and sends it with the next good copy. `last_copy` moves only
when there is a new file, at least once a night.

**Ad-hoc dump before a big change** (stays on the NUC, never copied to the NAS):

```bash
f=/var/backups/perfect-day/pre-<change>-$(date +%Y%m%d-%H%M%S).sql.gz
sudo sh -c "umask 077; docker exec perfect-day-postgres-1 sh -c 'pg_dump -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\"' | gzip > $f"
```

**Old dumps delete themselves** (Andrew, 2026-12-22): they are unencrypted copies of the
whole database. At the end of each nightly backup whose `result` is `ok`,
`backup-run.sh` deletes the dumps over 30 days old, by the file's modified time.

- Only regular files directly in `/var/backups/perfect-day/` named `pre-*.sql.gz` or
  `pre-*.dump`. Never `nightly/`, a symlink, or any other file, so **keep to those names**:
  a dump called anything else stays until you delete it. To keep one for longer, rename it
  (`keep-….sql.gz`).
- The newest 3 always stay, whatever their age.
- `restore.sh`'s safety dumps (`pre-restore-<time>.sql.gz`) follow the same rule and count
  towards the 3. After a restore you have 30 days to go back to one.
- After a failed night, a failed NAS copy or a clock that looks wrong, nothing is deleted.
- `backup.log` names what was deleted. `backup-status.json` has the last clean-up under
  `dumps` (`checked_at`, `deleted`, `error`). If a dump can't be deleted, `result` stays
  `ok`, `dumps.error` names it, the Backups card shows a warning, and the next good night
  tries again. Look at the file: `sudo ls -la /var/backups/perfect-day/; sudo lsattr /var/backups/perfect-day/`.

**Losing the NUC: rebuild on a new machine.** The order matters.

1. Install the OS and run `sudo ./scripts/nuc/00-bootstrap.sh`. **Do not run
   `10-secrets.sh`**, even though bootstrap names it as the next step: it would make
   a new `MASTER_SECRET`, and Postgres only reads its password the first time it
   starts.
2. Put the private key from the password manager in `/etc/perfect-day/backup.key`
   (`sudo install -m 600 /dev/stdin /etc/perfect-day/backup.key`, paste, Ctrl-D).
   Paste the whole line that starts with `AGE-SECRET-KEY-`.
3. Restore the config from the newest NAS night (or from the external drive, copied
   into `/var/backups/perfect-day/nightly/`):
   `sudo ./scripts/nuc/restore.sh <date> --from-nas --config-only`
4. Deploy: `sudo ./scripts/nuc/20-deploy.sh`. It only needs `/etc/perfect-day/app.env`
   to exist and never makes new secrets.
5. Restore the data: `sudo ./scripts/nuc/restore.sh <date> --from-nas`
6. Reinstall the nightly backup and the hourly copy of the list: `sudo ./scripts/nuc/30-backup.sh`. The key already
   exists, so it isn't regenerated. The first backup takes over the NAS's photo store,
   with every night it holds.

Tracker row 63 is a real run of this on a second machine.

### B8 — Validate production deployment

On the NUC:

```bash
cd /opt/perfect-day
sudo SMOKE_CLEANUP=1 ./scripts/smoke-test.sh https://perfectday-api.andrewlass.com
# Expect: 17 passed, 0 failed, then "Deleted N smoke-test user(s)"
```

`SMOKE_CLEANUP=1` lets the smoke test delete its accounts (and any an earlier failed run left) through the admin CLI. Run from anywhere else, the test still passes or fails the same way but skips the cleanup.

Then manually walk through the app at `https://perfectday.andrewlass.com`:
- Register with email+password
- Log in with Google OAuth
- Create a diary, connect Google Calendar
- Trigger a scan, verify a draft entry appears
- Edit and publish the draft

---

## B-Config — change an existing NUC's config

Use this whenever the hostnames or the Google client change. It edits files in place and keeps everything else in `app.env`, including `MASTER_SECRET`. **Do not re-run `10-secrets.sh` on a NUC that has data:** it regenerates `MASTER_SECRET`, and stored photos and Google tokens are encrypted with it.

```bash
# from your PC: copy the NUC client's JSON over (it holds the client secret)
scp pd-gcp-oauth-nuc-client.json andrew@<NUC_IP>:/tmp/
# on the NUC:
cd /opt/perfect-day
sudo ./scripts/nuc/15-update-config.sh --google-client /tmp/pd-gcp-oauth-nuc-client.json
shred -u /tmp/pd-gcp-oauth-nuc-client.json
sudo ./scripts/nuc/40-update.sh      # the web build bakes in the API URL and client ID
```

The script:
1. Sets `CORS_ORIGINS`, `GOOGLE_REDIRECT_URI`, `NEXT_PUBLIC_API_URL`, `WEB_BASE_URL` and `API_BASE_URL` (the addresses in emailed links, row 127) to the current hostnames. With `--resend-key` it also asks for the Resend key: [B-Email](#b-email--sending-email-through-resend-row-127).
2. With `--google-client`, sets `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and `NEXT_PUBLIC_GOOGLE_CLIENT_ID` from the file. It refuses a file whose redirect URI or JavaScript origin is not the NUC's, and changes nothing.
3. Rewrites `cloudflare-ddns.config.json` with the three current names and `proxied: true`, keeping the API token and zone ID (and dropping stray control characters). It refuses to keep a value that is not a real Cloudflare token (40 characters) or zone ID (32 hex characters). On 2026-11-16 the NUC's file held only placeholders (`x`), so the updater had never run.
   - **To enter the token and zone ID**, run it interactively: `sudo ./scripts/nuc/15-update-config.sh --ddns-credentials`. It asks for the token (hidden) and the zone ID, checks both, and creates the file if it is missing. The token is the `Zone.DNS:Edit` token for `andrewlass.com` ([`deploy/cloudflare.md`](cloudflare.md) § 2.1); the zone ID is on the zone's Overview page.
4. Copies each file it changes to `<file>.bak-<timestamp>` first, and never prints a secret.

Tests: `bash scripts/nuc/tests/update-config.test.sh` (not in CI).

**Town list for photo places (row 89).** The worker keeps GeoNames' town list in the database and downloads it again once it is older than `PLACE_LIST_MAX_AGE_DAYS` days (default 30; `0` = never download, keep what is loaded). `40-update.sh` adds the setting at 30. To change it:

```bash
sudo python3 scripts/nuc/lib/envfile.py set /etc/perfect-day/app.env PLACE_LIST_MAX_AGE_DAYS 60
cd /opt/perfect-day && sudo docker compose up -d worker beat admin
```

The admin panel's Site card shows "Town list: N towns, loaded … ago". It turns yellow when the list never loaded or is older than twice the setting (refreshes failing), with the last failure's reason. A failed download keeps the old list and is retried after 24 hours. The image build downloads a copy too; if GeoNames was down then, the worker loads the list within the hour.

**After a Google client change,** every user's Calendar and Photos connection belongs to the old client, so each user reconnects Google once. The move to the production project is one such change: [`google-production-project.md`](google-production-project.md).

## B-Update — routine update

**Row 127 (email through Resend):** set the Resend key **before** the first deploy of this release, or every email waits as pending until it is set: [B-Email § First deploy of this release](#first-deploy-of-this-release-row-127).

**Rows 95 and 112 (the AI agreement, migration 0039):** after this deploy every existing account sees the agreement once at its next visit, and **drafting and rule suggestions for a diary wait until its owner agrees**. Scans still run and entries are still made, without text; the worker logs `generate_draft_skipped_no_ai_agreement` for each. When the owner agrees, those entries are drafted (up to 50, newest first, `app/services/ai_catch_up.py`; the API logs `ai_agreement_catch_up` with the count). The owner's monthly drafts still apply.

**First update of a NUC deployed before 2026-11-16** (it still has the old scripts, which never deployed new code):

```bash
cd /opt/perfect-day
sudo git fetch origin && sudo git checkout main && sudo git pull --ff-only   # get the new scripts
cat last-deployed-sha                      # must exist; if not: echo <running sha> | sudo tee last-deployed-sha
docker image ls 'perfect-day-*'            # expect perfect-day-api, -worker, -beat, -web :latest
```

Then run [B-Config](#b-config--change-an-existing-nucs-config) if the hostnames or Google client changed, and the update below.

Builds the app images on the NUC from `main` (or a specific SHA), runs migrations and restarts the app services. Infra (Postgres, Redis, Garage) stays up. CI-built images pulled on a timer are planned (PoC 25.4, finding P-2).

```bash
ssh andrew@<NUC_IP>
cd /opt/perfect-day
sudo ./scripts/nuc/40-update.sh             # latest main
# or
sudo ./scripts/nuc/40-update.sh abc1234     # specific SHA
```

The script:
1. `git fetch`, then `git checkout main && git pull --ff-only` (or `git checkout <sha>`). If that changed `40-update.sh` itself, or any of its helpers in `scripts/nuc/lib/` (since 2026-12-23), the script starts again with the new copy ("40-update.sh or its lib/ helpers changed in this update; running the new copy", and a second log file). Without this, bash would finish the deploy with the old copy and the helpers it had already loaded, so a fix to either would apply one deploy late (`scripts/nuc/lib/self-update.sh`; each change to this works from the deploy after the one that brings it)
2. Re-renders `Caddyfile` from `Caddyfile.tmpl` using `FORTIGATE_LAN_IP` from `app.env`
3. If the commit differs from the one deployed, tags the running `perfect-day-{api,worker,beat,web}` images `:previous` and records that commit in `previous-deployed-sha`
4. `docker compose build api worker beat web` (the web bakes in `NEXT_PUBLIC_API_URL` and `NEXT_PUBLIC_GOOGLE_CLIENT_ID` from `app.env`), and pulls the Caddy image
5. `alembic upgrade head` for migrations
6. Restarts the app services; recreates `edge` and `cloudflare-ddns` so they reread their mounted files; pulls Garage and recreates it when its image or `deploy/garage/garage.toml` changed (it must come up healthy within 120s)
7. Polls `/readyz` for up to 90s, then requires `checks.storage` to be `ok` within 30s more (`/readyz` itself answers 200 with storage down); on failure tells you what to check and to run `50-rollback.sh`. Before that it adds any generated setting a newer release needs (today `GARAGE_RPC_SECRET`) to `app.env`, never printing it
8. Records the new SHA in `/opt/perfect-day/last-deployed-sha`, then runs `./scripts/smoke-test.sh` against the public API with `SMOKE_CLEANUP=1` (it registers two throwaway users and deletes every smoke-test user when it ends; a failed cleanup only warns)

Update logs land in `/var/log/perfect-day/update-<timestamp>.log`.

**Dump with `umask 077` in a subshell, never on its own line.** `sudo sh -c 'umask 077; …'` (as in § B7) keeps it to the dump. A bare `umask 077` stays in your shell and survives `sudo`, and since PR #122 the app runs as uid 10001 and reads the checkout git writes. `20-deploy.sh`, `40-update.sh` and `50-rollback.sh` now set `umask 022` themselves before git runs (`scripts/nuc/tests/deploy-umask.test.sh`). An older script that a deploy starts from does not, so check with `umask` (expect `0022`) before deploying from a shell that dumped. To repair a checkout written under 077: `sudo find /opt/perfect-day -path /opt/perfect-day/.git -prune -o -type f ! -perm -o=r -print` lists the files; `sudo chmod -R a+rX /opt/perfect-day` fixes them; then deploy again.

**The old containers' logs are kept** (row 74). Before step 5 stops the worker, the deploy copies the logs of the running `api`, `web`, `worker`, `beat`, `edge` and `admin` containers to `/var/log/perfect-day/containers/<UTC time>-deploy/<service>.log.gz`; a rollback does the same into `…-rollback/` before it replaces them. Root only (`0700`/`0600`), 14 days, 1 GB at most; a failed copy only warns. They hold visitors' IP addresses: `design/08-security-privacy.md` § Kept container logs. Read one with:

```bash
sudo ls /var/log/perfect-day/containers/
sudo zcat /var/log/perfect-day/containers/<folder>/api.log.gz | less
```

**A deploy recreates Postgres or Redis when their compose settings changed.** Step 5's `docker compose run --rm api alembic upgrade head` starts the API's dependencies, and Compose recreates one whose settings in `docker-compose.yml` changed (only `up --no-deps` skips them). The data is on its volume and is untouched, but the database restarts for a few seconds during the deploy, and that container's old log goes with it. Seen on 2026-12-04: the deploy of row 78 (PR #115) recreated Postgres with its new `log_min_messages=log` command, and the row counts matched before and after. So when a release changes the `postgres` or `redis` service, the deploy applies it, and the database restart falls inside the deploy.

Row 78's Postgres setting (`log_min_messages=log`: Postgres's own log writes no `ERROR` lines, which could print a failing row's values) is therefore applied by the deploy. Check it with:

```bash
sudo docker exec perfect-day-postgres-1 sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SHOW log_min_messages"'   # log
```

(On 2026-12-04 it was also saved with `ALTER SYSTEM SET log_min_messages = 'log'` before this was known; harmless, as the command line sets the same value. `ALTER SYSTEM RESET log_min_messages; SELECT pg_reload_conf();` removes it.)

## B-Storage — photo storage (Garage) and how it moved

Photos live in Garage (`dxflrs/garage`, the `garage` service, data in the
`perfect-day_garage_data` volume, config `deploy/garage/garage.toml`). Which store the
app uses is `S3_ENDPOINT_URL` in `app.env`; deploys fail unless `/readyz` reports
`storage: ok`, and refresh Garage when its version or config changes.

**The move from MinIO (tracker row 41).** MinIO's free edition stopped being published
and maintained in 2025, so Andrew chose Garage for its long-term support (2026-11-18).
- 2026-11-18: release 1 (#80) added Garage next to MinIO and a one-time switch script.
  It was rehearsed on the dev PC first (switch, a deletion carried back, a refused copy
  from an empty store, a pre-switch backup drilled into Garage).
- 2026-11-18 23:53 UTC, on the NUC: the switch copied all 55 objects (40.4 MB) as an exact
  copy, compared both stores, decrypted a sample, pointed the app at Garage, checked
  `storage: ok`, a live decrypt and the smoke test, and took a backup; the site was down
  for about a minute (`/var/log/perfect-day/switch-20261118-235218.log`). A drill on that
  backup passed. Andrew checked on his phone: "Photos look good. Performant as before."
- 2026-11-19: release 2 removed MinIO everywhere, at Andrew's request: the compose
  service, the switch script, the NUC's MinIO container, image and data volume, and the
  image backup on the dev PC. The encrypted NAS backups are the older copies.

**Garage updates** arrive through a deploy (`40-update.sh` pulls the pinned tag and
recreates Garage). `50-rollback.sh` does not undo them: see [B-Rollback](#b-rollback) for
going back a version by hand. v2.6.0 (2026-12-06) also serves a web admin page on the admin
port (3903); no compose file publishes that port, and a unit test keeps it that way.

Moving photos to another S3 server later uses the same pieces: `manage.py photos export`
piped into `photos import --exact`, then `photos digest` on both sides and `photos verify`
(see `docs/superpowers/specs/2026-11-18-garage-design.md`).

**Bring the photos back before the app goes live** after a storage move or a restore (row
94). The app hides a kept profile picture whose file the store says is gone and forgets it
after 7 days, so an app pointed at an empty or half-filled store for days would forget
pictures. `photos missing` and `avatars missing` must show `missing=0` before you start it.

## B-Admin — the admin panel (row 62)

A web page for what `admin.sh` does, plus the health of the NUC at a glance. Design:
`docs/superpowers/specs/2026-12-05-admin-panel-design.md`.

**Reach it:** `http://<NUC address>:8081` from a phone or computer on the home network.
Plain HTTP, no public name; from mobile data or anywhere outside the house it does not
answer (row 86 is HTTPS and outside access). Caddy's `:8081` listener passes the
connection's own address to the `admin` service, which accepts only
`ADMIN_ALLOWED_NETWORKS` and always refuses the FortiGate's address.

**Light or dark (row 118):** the System / Light / Dark buttons in the header save your
account's appearance setting, the same one as the main site's Profile → Appearance, so
changing it on either site changes both (on the other's next page load). "System"
follows the phone or computer.

**Make the admin account (once):**
```bash
cd /opt/perfect-day
sudo ./scripts/admin.sh users make-admin --email <an email you don't use on the site>
```
It asks for the password twice (at least 12 characters). That account can't use the
public site. Sign-in locks an address for 15 minutes after 5 wrong passwords; sessions end
after 30 idle minutes or 8 hours; deletes and plan changes ask for the password again after
15 minutes. Every action goes to `audit_log` (Recent admin actions on the home page).

**AI costs (row 109):** the AI costs page (`/ai-costs`, in the menu) shows what the AI
providers cost: today, the last 7 days, this month, last month and all time; the last 12
months with the cost per draft; this month by use and model, and by diary. The home page's
Scans and AI card shows this month's total. Users never see any of it. A model with no
known price is counted but not costed, and turns the card to warning: add its price to
`apps/api/app/services/ai_costs.py`. Calls before 2026-12-15 are estimates. Compare with
the Anthropic Console's bill now and then.

**Backlog (row 171):** what is being built, what waits for you, what has gone stale and what
comes next (`/backlog`, in the menu; the home page shows the counts). Read-only. The panel
copies the public repository's `backlog` branch every 5 minutes and the merged pull requests
every 15, without a key; the repository's name is `ADMIN_BACKLOG_REPO` in
`docker-compose.nuc.yml`. When GitHub can't be reached the last copy stays, and "Read from
GitHub" turns amber after an hour: look for `admin_backlog_unreadable` on the Logs page. To
change an item, use `scripts/backlog.py` (`CLAUDE.md` § Backlog).

What makes a skipped update show (row 172):
- **Went live:** the panel compares the commit in `deploy-status.json` with the merged pull
  requests, and remembers when each first went live. "Can't tell which pull requests are live"
  means the last deploy failed, its record can't be read, or its commit isn't in the
  panel's list: every pull request merged in the last 90 days.
- **Not touched for 30 days:** items left ready, design, waiting or live, in one folded line.
- **Pull requests with no row:** those that said "(no row)" in the last 30 days.
- **The GitHub check "Row in title"** (`.github/workflows/pr-title.yml`) fails a pull request
  that names no row. If it breaks and blocks every merge, take it off the required checks:
  GitHub, Settings, Rules, the rule for `main`.

**Mailbox (row 111):** families' messages from "Contact the developers" (`/mailbox`, in
the menu; the home page says "N new messages" while any are open). Each shows the
account, when it was sent, the text and the callback email: click it to reply from
pd@bdsys.net in your own email app, then press Done. Done messages move to a second list
and are kept until you delete them or the family's account is deleted; the page shows 20 at a
time, with **Older** for the rest.

An open message also shows the account as it is now (Google Calendar connection, entries,
shares, each diary's last scan and its error), and every message shows the browser,
country and IP it was sent from (row 123). "Not connected" can mean never connected,
disconnected by the family in Perfect Day, or connected without calendar access. The IP is
cleared after `LOG_RETENTION_DAYS`, as the logs are. **Delete** asks first, then removes
the message for good; copies stay in the nightly backups until those age out, about 3
months.

**Requests by IP** (`/logs/requests`): press the IP on a message to see what that address
asked the site for in the hour before it was sent: time, status, method, path and site. Or
open it from the Logs page and type an address; it goes back up to 7 days from the time you
pick. Everyone in one home, and sometimes many phones on one mobile network, share an
address, so some of the requests may be someone else's.

**If it refuses you (403):** check the allowed networks, which `40-update.sh` set from the
NUC's own subnet on the first deploy with the panel:
```bash
sudo python3 scripts/nuc/lib/envfile.py get /etc/perfect-day/app.env ADMIN_ALLOWED_NETWORKS
# change it (comma-separated CIDRs), then restart the panel:
sudo python3 scripts/nuc/lib/envfile.py set /etc/perfect-day/app.env ADMIN_ALLOWED_NETWORKS <cidr>
sudo docker compose --profile nuc up -d --no-deps --force-recreate admin
```
Empty means everyone is refused. On Andrew's NUC it was widened to `192.168.0.0/16` on
2026-12-05 (the house uses several 192.168 networks; the deploy had set the NUC's own
`/24`). Deploys keep a value once it is set. If a phone on another home network is still
refused with the wide list, the FortiGate is translating traffic between the home networks
to its own address, which the panel always refuses (it is also where internet traffic
comes from): turn off NAT on the FortiGate policy between those networks.

The panel doesn't delete admin accounts (yours included), so nobody locks themselves out
from a browser; remove one with `admin.sh`.

**The cards** (each is ok, warning or problem; a source it can't read is a problem, never
a blank):

| Card | Problem | Warning |
|---|---|---|
| Backups | last NAS success over 36 h ago; last result failed or nas_failed; the last drill failed; `backup-status.json` unreadable | last result warning (clock looked wrong); an old database dump could not be deleted (§ B7); no drill yet or none in 90 days; no offsite copy recorded or none in 90 days |
| Storage | Garage unhealthy or unreachable; disk free under 10% | disk free under 20% |
| Site | last deploy failed, or `deploy-status.json` unreadable; API, web or worker not answering, or beat's heartbeat over 15 min old; certificate under 14 days, or its date not set | certificate under 60 days |
| Scans and AI | its numbers unreadable | failed or partial scans in 24 h; Google connections dropped in 7 days; AI fallbacks this month; the weekly model check warned, is over 8 days old or never ran |
| People | an account or diary overdue for deletion by more than 2 h; its numbers unreadable | |

"Offsite copy taken" on the Backups card records today's date, for the external-drive copy.

**The status folder:** `/var/log/perfect-day/status/` (root only, 0700) holds
`backup-status.json` (nightly backup, with `nas_nights` and `dumps`),
`deletions-status.json` (the hourly list of deletions, row 67), `drill-status.json` (`drill.sh`)
and `deploy-status.json` (`40-update.sh`; `50-rollback.sh` adds what it went back to). It is mounted read-only into `admin` only.
`40-update.sh` creates it and moves the older `backup-status.json` in, leaving a symlink.

**Certificate date:** `ORIGIN_CERT_NOT_AFTER` in `app.env`; update it at renewal
(`deploy/cloudflare.md` § Section 4).

**Deploys** check the panel after the smoke test (`/login` on the NUC's address must answer
200). A rollback past this release leaves the newer `admin` container running.

## B-Logs — collected logs (row 115)

Our containers' lines and the NUC's own (kernel, Perfect Day's units, Docker's warnings)
go to Fluent Bit, the `logs` service, which files them in the `perfectday_logs`
database. Read them on the admin panel's **Logs** page; problems show in **Needs
attention** at the top of the home page. Privacy: `design/08-security-privacy.md` §
Collected logs.

**How the NUC loads it:** `COMPOSE_FILE=docker-compose.yml:docker-compose.nuc.yml` in
`app.env`, set by `40-update.sh` (and removed by `50-rollback.sh` when it goes back to a
release without the file). Every `docker compose` command in `/opt/perfect-day`, the
boot service's included, uses both files.

**Change how long lines are kept** (whole days, default 90):

```bash
cd /opt/perfect-day
sudo python3 scripts/nuc/lib/envfile.py set /etc/perfect-day/app.env LOG_RETENTION_DAYS 120
sudo docker compose --profile nuc up -d --no-deps worker beat
```

The worker prunes at 04:30 UTC. A value below 1 is refused (90 kept; the worker logs
`log_retention_days_refused`). A value above 36500 (100 years) counts as 36500
(`log_retention_days_capped`).

**Check it:**

```bash
docker inspect -f '{{.HostConfig.LogConfig.Type}}' perfect-day-api-1   # fluentd
docker compose --profile nuc logs --tail=20 logs                       # Fluent Bit itself
docker stats --no-stream perfect-day-logs-1
sudo docker compose --profile nuc exec -T postgres sh -c \
  'psql -U "$POSTGRES_USER" -d perfectday_logs -c "SELECT data->>'"'"'service'"'"', count(*), max(time) FROM log_lines GROUP BY 1 ORDER BY 3 DESC"'
```

**Restart Fluent Bit:** `sudo docker compose --profile nuc up -d --no-deps --force-recreate logs`.
While it is down, Docker holds up to 10,000 lines per container in memory and sends them
when it is back; past that, lines are dropped. Lines wait on disk while the logs
database is down. "No new log lines for N min" in Needs attention means nothing has
arrived for 15 minutes.

**The first deploy with it** (2026-12-17) recreated postgres, redis and garage once, so
their logs go to Fluent Bit too: a few seconds without the database, cache and photo
store; their data stays in their volumes. Later deploys don't.

**Not backed up:** the nightly dump takes the app's database only.

**Errors on the home page, and the Logs page's refresh (row 120).** Needs attention counts
critical and error lines over the last 24 hours, minus "Don't count" rules: "3 errors in the
last 24 hours (newest 4 h ago)", red while the newest is under an hour old, amber after; it
links to those lines on the Logs page. The Logs page refreshes every 10 s, 30 s, 1 min or
5 min (**Every**, kept in that browser), with a bar filling to the next refresh; Pause and
an open Details panel stop it, and Resume or Close refresh at once.

**Log rules (row 117).** The Logs page links to **Log rules**: lines not to count
(kept, tagged "known", left out of Needs attention's error count) or not to keep
(dropped by Fluent Bit). Add one from any line with the side panel's **Add rule from this
line**; the form shows what it matches in the last 24 h before you save it. The admin
panel writes the "Don't keep" rules to `rules.tsv` in the `log_rules` volume (mounted
read-only into `logs`) on every change and every minute; Fluent Bit rereads it every
minute. The worker deletes lines already stored that match within 15 minutes. If a rule
hides too much, delete it on the page: new lines are kept again within a minute (the
dropped ones are gone). Check the file the collector sees:

```bash
docker compose --profile nuc exec -T admin cat /var/lib/perfect-day/log-rules/rules.tsv
```

**Tracebacks** from a container arrive as one entry (Fluent Bit's `pd_python` rule in
`deploy/fluent-bit/fluent-bit.yaml`), ending with the exception.

## B-Firewall — the web firewall, CrowdSec (row 161)

Caddy asks CrowdSec about each request for the site and the API (not the admin panel).
**It only watches for now:** every request goes through, and matches are written down.
Turning on blocking is a later release that Andrew approves first. Nothing is sent to
CrowdSec's makers (`DISABLE_ONLINE_API`), and nobody is banned.

**Read it:** the admin panel's **Web firewall** page, or the same rows on the NUC:

```bash
sudo ./scripts/admin.sh firewall --since 7d          # 24h (default), 7d or 30d
sudo ./scripts/admin.sh firewall --since 24h --json  # one JSON object a line
```

A row has the time, address, page and rules. It never has the words that matched, the
query or a private link's token. Numbers: Grafana's Components dashboard, last row.

**Turn it off** (Caddy stops asking; a second or two without the site while Caddy restarts):

```bash
cd /opt/perfect-day
sudo python3 scripts/nuc/lib/envfile.py set /etc/perfect-day/app.env EDGE_CROWDSEC off
sudo docker compose --profile nuc up -d --no-deps --force-recreate edge
```

`on` in place of `off` turns it back on. If CrowdSec itself stops, pages still load,
without its checks ("Web firewall down" emails after 10 minutes).

**Rules.** `perfect-day-crowdsec-rules.timer` fetches the known-hole rules daily at 12:30
UTC and loads them without a restart. If new rules don't load cleanly, the old ones stay
and the run counts as failed. The result is in
`/var/log/perfect-day/status/crowdsec-rules.json`; "Web firewall rules are old" emails when
a run failed or none has worked for 7 days. Run it now: `sudo ./scripts/nuc/crowdsec-rules.sh`.
The OWASP rules (4.31) and CrowdSec itself change only with a release, because new ones
could stop ordinary writing: "New web firewall rule set" emails when one is out, and
Dependabot raises new CrowdSec and Caddy versions.

**Caddy is our own build** (`deploy/caddy/Dockerfile`: stock Caddy plus the CrowdSec
add-on). GitHub builds it (`edge-image.yml`) and the NUC pulls it from
`ghcr.io/bdsys/perfect-day-edge`. A changed Dockerfile needs a new tag in
`docker-compose.nuc.yml`.

**Rollback:** `50-rollback.sh` past the first release with CrowdSec stops its container and
goes back to stock Caddy. The timer stays; turn it off with
`sudo ./scripts/nuc/crowdsec-rules.sh --off`.

## B-LocalAI — the local AI gateway (row 28)

Perfect Day can write drafts with a model on Andrew's laptop before it asks Claude. The laptop's models sit behind LiteLLM, which runs on this NUC in Andrew's other project (`llm-hub`, from `local-llm-project`). It ships **off**: with the switch off, or the gateway not set up, drafts go to Claude, then Gemini, exactly as before.

**How a draft uses it.** When the admin panel's switch is on, the gateway is set up, and the last 10-minute check passed (under 30 minutes old), the worker asks the gateway first, for the model group `perfect-day`, with 90 seconds at most (15 inside "Generate rules with AI"). Anything that goes wrong (no answer, a timeout, a reply that isn't JSON or fails the fact check, a reply not from a laptop model) sends the same request on to Claude at once, with no second try on the laptop. A timeout skips the gateway for 10 minutes. A laptop draft counts toward the free plan's 5 AI drafts a month like any other.

**Laptop only, checked twice.** Every 10 minutes the worker asks LiteLLM's `/model/info` which deployments are in `perfect-day`, and refuses the group unless every one has a `model_info.id` starting `laptop-`. Every reply must also carry LiteLLM's `x-litellm-model-id` header naming a `laptop-` deployment, and no fallback count; otherwise it is thrown away, Claude writes the draft, and **the switch turns itself off** until a person turns it on again (the card says so). Each request also tells LiteLLM never to fall back (`disable_fallbacks`). **Never add a fallback for `perfect-day` in `router_settings.fallbacks`**: `/model/info` cannot see fallbacks. LiteLLM documents that `disable_fallbacks` stops every fallback for the request, and the reply check plus the switch turning off are there in case it does not.

**The network: llm-hub's, never Perfect Day's.** Perfect Day is only a user of the gateway, and the gateway is independent (Andrew, 2026-12-06): nothing in `llm-hub` may need Perfect Day. So `llm-hub` owns a network, `llm-hub-clients`, with only its LiteLLM on it (its other network holds a Docker socket proxy, which is why Perfect Day never joins that one). Perfect Day's compose file does not name it. `scripts/nuc/llm-gateway-attach.sh` joins Perfect Day's **own** `api` and `worker` to it when the gateway is set up and the network exists, and otherwise does nothing (drafts go to Claude). It runs after every deploy and rollback, and from a timer every 10 minutes (`perfect-day-llm-gateway-attach.timer`, installed by `40-update.sh` while the gateway is set up), because a reboot or a deploy recreates the containers without the attachment and `llm-hub` may come up later than Perfect Day. Either project can be stopped, redeployed or removed without the other failing to start.

It also self-heals: Docker will not start a stopped container whose network was deleted (seen 2026-12-06), so an `api` or `worker` stopped with "network … not found" is recreated on the next run. And it removes `perfect-day-llm-gateway`, the network the first version (PR #132) had Perfect Day own, once nothing is on it.

### Set it up (once)

Each step that changes `llm-hub` needs Andrew's OK: it is his other project.

1. In `local-llm-project`: merge the PR that adds the `perfect-day` group (laptop deployments only, ids starting `laptop-`, no fallback) and the `llm-hub-clients` network that LiteLLM sits on (llm-hub owns it). On the NUC copy in only the changed files (the PR names them) and restart LiteLLM **only** with its canary script, `scripts/restart-litellm.sh` (never `docker compose restart litellm`). Check the network exists with only LiteLLM on it:
   ```bash
   docker network inspect llm-hub-clients --format '{{range .Containers}}{{.Name}} {{end}}'
   # llm-hub-litellm-1
   ```
2. Give Perfect Day the address and key. The key is `LITELLM_MASTER_KEY` from `local-llm-project`'s `nuc/.env`; type it at the hidden prompt, never on the command line:
   ```bash
   cd /opt/perfect-day && sudo ./scripts/nuc/15-update-config.sh --llm-gateway
   # LiteLLM gateway URL [http://litellm:4000/v1]:   (Enter)
   # LiteLLM gateway key (hidden):
   sudo ./scripts/nuc/40-update.sh      # api and worker read app.env only at start; it also attaches them
   docker network inspect llm-hub-clients --format '{{range .Containers}}{{.Name}} {{end}}'
   # llm-hub-litellm-1 perfect-day-api-1 perfect-day-worker-1
   systemctl list-timers perfect-day-llm-gateway-attach.timer
   ```
3. Within 10 minutes the admin panel's **Local AI (gateway)** card shows the check. It stays "Off" until someone turns it on.
4. With the laptop awake, judge the model on real entries (writes nothing, uses nobody's AI drafts):
   ```bash
   sudo ./scripts/admin.sh llm compare --limit 10
   ```

### Turn it on or off

The **Turn on** / **Turn off** button on the card (admin panel, `http://<NUC address>:8081`). It takes effect on the next draft, with no deploy or restart, and each flip is in the audit list (`admin.llm_gateway.on` / `.off`). Off is always safe.

The card says:
- **Not set up**: no URL in `app.env`. No button.
- **Off: drafts go to Claude**. With a warning and "Turned off by itself" when a reply came from a model not on the laptop: look at LiteLLM's `perfect-day` group before turning it on again.
- **On**: the last check passed; it shows when, and how many drafts the laptop wrote in the last 24 hours.
- **On, but not in use: drafts go to Claude** (warning): the check failed (it names the reason: `unreachable`, `error`, `no_group`, `not_laptop_only`, `not_laptop`), is older than 30 minutes, or has not run yet.

Why a draft left the gateway is in the worker log, without any event text:
```bash
docker logs perfect-day-worker-1 --since 1h 2>&1 | grep -E 'llm_gateway_(fell_through|check_failed)'
```

### Remove it

Turn it off on the card. To take the settings out too, remove both with `sudo python3 scripts/nuc/lib/envfile.py unset /etc/perfect-day/app.env LLM_GATEWAY_URL` (and the same for `LLM_GATEWAY_KEY`), then `sudo ./scripts/nuc/40-update.sh`: with no URL it removes the timer, and the recreated `api` and `worker` are no longer on `llm-hub-clients`. Nothing in `llm-hub` needs changing, in any order; `99-teardown.sh` removes the timer too.

## B-Email — sending email through Resend (row 127)

Perfect Day sends four kinds of email: confirm your email (new accounts), password reset, a link to restore a deleted account (row 49; again the day before it is gone, both shown as `account_restore`), and the weekly round-up (Saturday morning, a link and counts only). They go through Resend's API from `Perfect Day <no-reply@perfectday.andrewlass.com>`. Design: `docs/superpowers/specs/2026-12-20-email-design.md`.

### First deploy of this release (row 127)

Set the key **before** the deploy, so the first deploy already sends and the NUC builds the images once:

1. **Make the key** in Resend: [Make a sending-only key](#make-a-sending-only-key) below.
2. **Get the new scripts** (the deploy would pull them too, but `--resend-key` must exist first):
   ```bash
   sudo sh -c 'umask 022; cd /opt/perfect-day && git checkout -q main && git pull --ff-only'
   ```
   (`umask 022` inside the command: the API image copies this checkout and runs as uid 10001, § B-Update.)
3. **Give the key to the NUC**, at the hidden prompt:
   ```bash
   cd /opt/perfect-day && sudo ./scripts/nuc/15-update-config.sh --resend-key
   # Resend API key (hidden):
   ```
4. **Deploy:** `sudo ./scripts/nuc/40-update.sh`. It also moves `EMAIL_FROM` off `pd@bdsys.net`, adds `WEB_BASE_URL` and `API_BASE_URL`, and removes `SENDGRID_API_KEY` (below).

Then [check it sends](#check-it-sends) and [revoke the old SendGrid key](#revoke-the-old-sendgrid-key).

**If the deploy already ran without the key:** nothing was lost. In production, with `RESEND_API_KEY` empty the worker sends nothing and leaves every email **pending** in the outbox (worker log: `email_not_sent reason=no_resend_key waiting=N`; the Email card lists them as `pending`). Set the key (steps 1 and 3) and restart the app containers, with no build: `cd /opt/perfect-day && sudo docker compose --profile nuc up -d --no-deps --force-recreate api worker beat`. Within a minute the waiting emails go. Reset links last one hour, so a reset email that waited longer arrives with a link that has expired: tell anyone who asked for one in that window to use **Forgot password** again. Confirm links last 7 days.

### Without a key

**With `RESEND_API_KEY` empty, nothing is sent.** In production (`ENV=production`) the worker leaves the emails pending until a key is set, as above (ruling R18). Only dev and test (`ENV=dev` or `test`: local, CI, the browser tests) use the log sender, which writes each email to the worker's log (`email_logged`, the address masked) and marks it sent without sending it. To see which case you are in, check the key's length ([Check it sends](#check-it-sends)) or the worker log:
```bash
docker logs perfect-day-worker-1 --since 1h 2>&1 | grep email_not_sent   # lines here: no key, emails waiting
```

**What a deploy sets up.** `40-update.sh` (through `scripts/nuc/lib/email-env.sh`) brings `app.env` up to date at every deploy, printing setting names, never values: `EMAIL_FROM` moves off the old template's `pd@bdsys.net` (any other value is kept, with a warning if its address is not at `perfectday.andrewlass.com`, which Resend would refuse); `WEB_BASE_URL` and `API_BASE_URL` are added from `CORS_ORIGINS` and `NEXT_PUBLIC_API_URL` if missing; `SENDGRID_API_KEY` is removed; `RESEND_API_KEY` is added empty if missing and never overwritten.

### Make a sending-only key

In Resend (Andrew's account): **API Keys → Create API Key**. Name `perfect-day-nuc`; permission **Sending access** (the API calls it `sending_access`: "Can only send emails"); domain `perfectday.andrewlass.com`, so the key can send only as that domain. Resend shows the key once ("You cannot view or edit an API key value after it has been created"): <https://resend.com/docs/dashboard/api-keys/introduction>, <https://resend.com/docs/api-reference/api-keys/create-api-key>. Copy it straight into the `--resend-key` prompt (and the password manager if you want a copy); never into a chat, a file in the repo or a command line.

`15-update-config.sh --resend-key` refuses anything that does not look like a Resend key (`re_…`), and refuses a key given on the command line (`--resend-key re_…`) without echoing it: that key is now in your shell history, so remove it in Resend and make another. It also sets `WEB_BASE_URL` and `API_BASE_URL` from the hostnames, copies `app.env` to `app.env.bak-<timestamp>` first, and never prints the key.

### Check it sends

The key is set (prints the length only):
```bash
sudo python3 /opt/perfect-day/scripts/nuc/lib/envfile.py get /etc/perfect-day/app.env RESEND_API_KEY | tr -d '\n' | wc -c   # 0 = empty: nothing is sent
```
Then on the site, signed out, use **Forgot password** with your own (non-admin) account's address. Within about a minute the email arrives (a reset link, or for an account that signs in with Google, "This account signs in with Google"; either proves sending; Gmail's **Show original** says SPF and DKIM `PASS`), and the admin panel's **Email** card (`http://<NUC address>:8081`) shows `password_reset to a•••@…` as `sent`, with **Sent today** one higher. Resend's dashboard (**Emails**) lists it too.

### Revoke the old SendGrid key

Done 2026-12-21 (Andrew). `perfect-day-poc`, made in the old § A4: in SendGrid, **Settings → API Keys**, delete it. The app never used it, but copies of `app.env` from before this release (the `app.env.bak-*` files and the nightly backups of `/etc/perfect-day/`) still hold it; revoking it makes those copies harmless.

### What the Email card says

- **Sent today: N of 100**: emails sent since 00:00 UTC, including mail to accounts deleted since (the count is kept apart from the emails); Resend's free plan allows 100 a day. From 90 the round-ups wait until the next day ("Round-ups are waiting until tomorrow"); confirm, reset and restore emails still go.
- **Failed, last 24 h**: emails that gave up (after 1 min, 5 min, 30 min and 2 h retries, a round-up then every 2 h for a day, or at once for an error a retry can't fix). Each failed email in the newest 10 says why, in plain words with what to do, then its code: Resend's (`401:…` a refused key or sender, `422:…` an address or field it won't take, `5xx:…` a problem on Resend's side), `network`, or `error:<type>` for an error in the app. The Needs attention line names the latest failure's reason and time and links to the worker's log at that moment; every failed try is there as `email_send_failed` (code, kind, try, whether it gave up; never the address), and a crash outside the sender also as `email_dispatch_failed`. Emails to accounts deleted since are gone from this count. Any failure turns the card to warning. A wrong or removed key fails every email at once with `401` or `403`: make a new key and set it (below).
- The newest 10 emails: kind, the address masked, status (`pending`, `sent`, `failed`, `skipped`) and when. `skipped` is a round-up its person turned off, or an account asked to be deleted, before it went, a restore link whose account was restored before it went, or an address at a test domain such as `example.com` (`reserved_domain`: the deploy's smoke test signs up there, PR #221); none of these is sent. Never a subject or a body.
- **Waiting**: emails not sent yet, and when the oldest was queued. When none is due yet, it adds the next try's time (UTC): an email in a retry's backoff, a round-up held by the cap, or a Resend limit (the worker logs `email_limit_hit`; the per-second limit clears within a minute, the daily or monthly quota holds every email until midnight UTC). None of these is a problem by itself. Under Needs attention, "N emails due and not sent, the oldest for X" (`email-waiting`) is: emails whose time has come and that still haven't gone after 10 minutes. That is no key (see the worker log line above), or a stopped worker or beat (the Logs page).

### Change or remove the key

A new key: [make one](#make-a-sending-only-key), run `sudo ./scripts/nuc/15-update-config.sh --resend-key`, restart the app containers (`cd /opt/perfect-day && sudo docker compose --profile nuc up -d --no-deps --force-recreate api worker beat`; they read `app.env` only at start), [check it sends](#check-it-sends), then remove the old key in Resend (**More options → Remove API key**). To stop sending: `sudo python3 /opt/perfect-day/scripts/nuc/lib/envfile.py set /etc/perfect-day/app.env RESEND_API_KEY ''` and restart the same way; emails then wait as pending, and go when a key is set again.

Tests: `bash scripts/nuc/tests/resend-key.test.sh`, `bash scripts/nuc/tests/email-env.test.sh` (both in `make test-scripts`); the production guard: `apps/api/tests/integration/test_email_outbox.py`.

## B-Telemetry — performance data to Grafana Cloud (row 81)

The api, worker, beat and web send how long each page and job took, and whether it worked, to a collector container (`telemetry`, Grafana Alloy). The collector deletes anything private, reads PostgreSQL, Redis, Garage, Caddy and the NUC's own numbers, and sends it all to Grafana Cloud. It ships **off**: nothing is sent, and no collector runs, until you set it up. Design: `docs/superpowers/specs/2026-12-21-row-81-performance-monitoring-design.md`. What is never sent: `design/08-security-privacy.md`. Dashboards: `deploy/grafana/`.

**Plain `docker compose` needs `sudo` now.** With telemetry on, `app.env` holds `COMPOSE_PROFILES=telemetry`, and the collector reads `/etc/perfect-day/grafana.env`, which only root can read. So a plain `docker compose …` without `sudo` fails. Write `sudo docker compose --profile nuc …` (an explicit `--profile` replaces `COMPOSE_PROFILES`, so those commands never touch the collector) or `sudo docker compose --profile telemetry …` for the collector.

### Set it up (once)

1. Before turning it on, note the NUC's memory (you compare after 24 hours, see [Memory](#memory)):
   ```bash
   free -m; docker stats --no-stream; swapon --show
   ```
2. At grafana.com, open the stack → **OpenTelemetry → Configure**. Note the **OTLP endpoint** (`https://otlp-gateway-….grafana.net/otlp`) and the **instance ID** (a number). **Don't create the token on that tile:** a token that a Grafana app or setup tile makes for you can carry extra scopes such as `logs:write` (Grafana's docs say so for one of its apps: [the scopes on your token](https://grafana.com/docs/learning-hub/intro-to-agent-observability/04-authenticate-the-sdk/15-the-scopes-you-just-selected/)), and nothing here sends logs. Make the policy yourself so you choose every scope ([Grafana: create a custom access policy](https://grafana.com/docs/grafana-cloud/send-data/traces/set-up/add-access-policy/)):
   1. Launch the stack, then **Administration → Users and access → Cloud access policies → Create new access policy**. Give it a display name (for example `perfect-day-nuc`). Realm: this stack only. Scopes: tick **Write** on the **Metrics** line and **Write** on the **Traces** line, nothing else. **Create**.
   2. On that policy, **Add token**.
   3. Before you copy the token, look at the policy's scope list once more: exactly `metrics:write` and `traces:write`. Such a token can send data and can't read anything.
3. On the NUC, in your own terminal (never in chat, email or a file), run:
   ```bash
   cd /opt/perfect-day && sudo ./scripts/nuc/15-update-config.sh --grafana-cloud
   # Grafana Cloud OTLP endpoint:        (paste)
   # Grafana Cloud instance ID:          (paste)
   # Grafana Cloud access policy token (hidden):   (paste; nothing shows)
   ```
   On the NUC the token lives only in `/etc/perfect-day/grafana.env` (root, mode 600): never in `app.env` or on a command line, and the script keeps no `.bak` copy of it. The script refuses a value on the command line. The nightly encrypted NAS backup ([B7](#b7--backups)) copies all of `/etc/perfect-day/`, so `grafana.env` with it: see [Turn it off](#turn-it-off).
4. Deploy: `sudo ./scripts/nuc/40-update.sh`. It sets `OTEL_EXPORTER_OTLP_ENDPOINT`, `ADMIN_TELEMETRY_URL` and `COMPOSE_PROFILES` in `app.env`, creates the collector's read-only database role, starts the collector, and restarts the apps so they send to it.
5. [Check it](#check-it). Then import the dashboards: `deploy/grafana/README.md`.

### Check it

- **Admin panel** (`http://<NUC address>:8081`), the **Performance data** card. "Collector: running", with a count of what it has sent that keeps rising, is healthy. It shows a problem, **down**, when the collector isn't answering, and **not-sending** when the count hasn't changed for 15 minutes (a wrong or deleted token, or Grafana Cloud unreachable).
- **The container's log** (it never prints the token):
  ```bash
  cd /opt/perfect-day && sudo docker compose --profile telemetry logs --tail=50 telemetry
  ```
  Repeated `401` or `403` from Grafana means the token or instance ID is wrong: run step 3 again. Repeated timeouts mean Grafana Cloud is unreachable; the collector keeps a bounded queue and then drops data, and the apps are not held up.
- **Ready** (from inside the compose network; the collector publishes no port):
  ```bash
  sudo docker compose --profile nuc exec -T api python -c "import urllib.request; print(urllib.request.urlopen('http://telemetry:12345/-/ready').read())"
  ```

### Change the token

Make a new token as in step 2, run step 3 again (it overwrites `grafana.env`, keeping no copy on the NUC), then `cd /opt/perfect-day && sudo docker compose --profile telemetry up -d --no-deps --force-recreate telemetry` (the collector reads the file only at start). Then delete the old token in Grafana (Administration → Users and access → Cloud access policies): the NAS backups still hold it until they age out.

### Turn it off

```bash
cd /opt/perfect-day && sudo ./scripts/nuc/15-update-config.sh --grafana-cloud off
```

This takes effect at once: it deletes `grafana.env` and any copy of it on the NUC, takes the three settings out of `app.env`, stops and removes the collector, and recreates the admin panel so its Performance data card goes (if that fails it says so; if the panel then doesn't open, `cd /opt/perfect-day && sudo docker compose --profile nuc up -d admin` starts it again). Nothing leaves the NUC after that. The apps still hold the old setting until they next restart (the next `40-update.sh`); until then their sends fail quietly, with one warning every 10 minutes in their logs. The `--grafana-cloud` option takes no value but `off`.

Then **delete the token in Grafana** (Administration → Users and access → Cloud access policies). Removing the file doesn't revoke it, and the nightly NAS backups made while it was on still hold `grafana.env` until they age out ([B7](#b7--backups)). Revoking the token is what makes those copies harmless.

**Stopping it by hand** (to see if it is the cause of something; the setup stays):

```bash
cd /opt/perfect-day && sudo docker compose --profile telemetry stop telemetry
sudo docker compose --profile telemetry up -d --no-deps telemetry      # start again
```

`40-update.sh` starts it again while `grafana.env` exists. To keep it stopped, turn it off as above.

### After a reboot

The boot unit (`--profile nuc up -d`) neither starts nor stops the collector, and couldn't: it runs as `perfectday`, who can't read `grafana.env`. Docker brings the collector back itself (`restart: unless-stopped`) and the unit's `down` leaves it alone. A collector you stopped by hand with `docker stop` stays stopped.

### Deploy marks (2026-12-23)

Each deploy and rollback draws a line on the Grafana dashboards: blue for a deploy, orange for a rollback, red for a failure (`deploy/grafana/README.md` § Deploy marks). The deploy prints `Deploy mark: sent (…)`, or why not: `not set up` (no `/etc/perfect-day/grafana-deploy-mark.env`), `not sent (HTTP 401)` (the key was deleted or replaced: make a new one) or `not sent (Grafana did not answer)`. None of these fails the deploy.

Make or replace the key from a machine with the Grafana admin key (it is never shown):

```
python3 scripts/grafana/apply.py deploy-marker | ssh-nuc 'sudo install -m 600 -o root -g root /dev/stdin /etc/perfect-day/grafana-deploy-mark.env'
```

Turn the marks off: `sudo rm /etc/perfect-day/grafana-deploy-mark.env`, and delete the service account `pd-nuc-deploy-marks` in Grafana (Administration, Users and access, Service accounts).

### When an alert arrives (2026-12-23)

Grafana emails `pd@bdsys.net`, and texts Andrew for "down" between 09:00 and 21:00 Pacific. What each alert means and how it is set up: `deploy/grafana/README.md`. First open the front page, Grafana **Dashboards → Perfect Day → at a glance**.

- **Website down or API down:** nothing answers from outside.
  1. Is the NUC on, and reachable at home? `ssh-nuc`.
  2. `cd /opt/perfect-day && sudo docker compose --profile nuc ps`: every service `Up`?
  3. `curl -s localhost/readyz` on the NUC: which of postgres, redis and storage is not ok? (Storage down still answers 200; the outside check reads the body.)
  4. If the NUC is fine, the trouble is the home internet, the FortiGate or Cloudflare (`deploy/cloudflare.md`, `deploy/nuc.md`).
- **Site slow:** open the front page's "Slowest requests" and open the slowest. The timeline shows whether the time went to the database, Redis, photo storage or an outside call. "The NUC" row shows whether memory or processor was short then.
- **API errors:** the admin panel's Logs page (level error), and the front page's slowest-requests list. A failed request shows its exception type.
- **NUC silent:** the collector stopped sending. `sudo docker compose --profile telemetry ps` and `... logs --tail=50 telemetry`. If the NUC itself is off, "down" fires as well.
- **NUC disk filling:** `df -h`, then `sudo du -xh --max-depth=2 /var | sort -h | tail`. Usual suspects: hand-made dumps in `/var/backups/perfect-day/`, Docker's old images (`sudo docker image prune`; keep `:previous`), crash dumps in `/var/crash/`.
- **NUC memory low:** `free -m` and `sudo docker stats --no-stream`; the components dashboard's "Memory by app". The NUC is shared, so the culprit may not be ours.
- **NUC running hot:** check the fan and the vents. It slows itself at 100 °C, which shows as "Site slow".
- **NUC restarted:** if nobody restarted it, the watchdog did (§ B-Watchdog): look for a dump in `/var/crash/` and the previous boot's last lines, `sudo journalctl -b -1 -n 100`.
- **Backup problem:** the Backups card on the admin panel's home page, or `sudo cat /var/log/perfect-day/status/backup-status.json`, says why; § B7. If that shows last night's run ok, the numbers file is stale or missing: `ls -l /var/log/perfect-day/metrics/` (rewritten on every status write).
- **Deploy failed:** the newest `/var/log/perfect-day/update-*.log`. Production may be on the old version or half-way: `sudo ./scripts/nuc/50-rollback.sh` goes back one deploy (§ B-Update). Clears with the next good deploy.
- **Background work stopped:** no scans, drafts or emails. `sudo docker compose --profile nuc ps`: are `worker`, `beat` and `redis` up? Then their lines on the admin panel's Logs page. `sudo docker compose --profile nuc restart worker beat` once the cause is known.
- **Real visitor check failing:** a browser could not sign in, open the diary and entry, or see the photo, from either place, for 35 minutes, even though the home page may load. Grafana **Testing & synthetics → Synthetics → real-visitor** shows which step failed, with the run's log. If every step fails at sign-in after a password change, the NUC's copy and Grafana's secret differ: set both again (§ Real-visitor check below).

- **AI failing:** more than half of at least 3 AI calls in the last hour did not answer usably. Overview → **AI** row shows which outcome and which provider. `error` from both providers usually means a provider outage or a key that stopped working (the provider's status page; the admin panel's AI costs page lists each call). `unusable` means the model answered but cut off or declined. The alert counts provider failures only: a reply our own checks rejected still counts as `answered`. Drafts already wait for review, so nothing wrong reaches a family; the entries stay as they were.

- **Photo uploads failing:** at least 6 upload tries by people signed in were cut off or hit an error of ours in an hour, over 20% of their tries (`deploy/grafana/README.md` § Photo uploads). Overview → **Photo uploads** shows which. `cut_off`: the photo stopped arriving; the API's `upload_cancelled` log lines (admin panel, Logs) say how many bytes came. Many at exactly 65535 is the stall between Cloudflare and the NUC (tracker row 153); mixed sizes are usually one phone with a bad connection. `error`: look for `unhandled_exception` in the API's logs, and check storage on `/readyz`.

- **Guest photo uploads failing:** 2 or more tries on a guest photo link in an hour were cut off or hit an error of ours. Same causes as above, but the guest page does not send a photo again (tracker row 163), so the photo is lost unless the guest picks it again. The page tells them which ones failed if it is still open; the family may want to ask them.

- **Uptime target burning fast / slowly:** more API requests than the 99.5% target allows are failing or taking over 1 second (`deploy/grafana/README.md` § Uptime target). At a glance → **Where to look** shows the slowest routes and requests; click a request for where its time went. Slow photos (`GET /v1/photos/{photo_id}`) were the usual cause before #289. A 5xx burst also fires "API errors".

Every `docker compose` command on the NUC needs `sudo`: the collector's settings file is readable by root only.

### Real-visitor check (row 135)

The test account `real-visitor-check@example.com` (made-up data only; `deploy/grafana/README.md` § Real-visitor check). Its password never goes on a command line or to a terminal. To set it the first time, or to change it:

```bash
# On the NUC: a new password, readable by root only.
sudo sh -c 'umask 077; openssl rand -base64 24 > /etc/perfect-day/real-visitor.password'
# The account (the first time). There is no password change for it: to change the password, delete
# it for good (`sudo ./scripts/admin.sh users delete --hard --email real-visitor-check@example.com`;
# the account is gone once the hard-delete job has run), then make it again here and seed it again.
sudo sh -c './scripts/admin.sh users create --email real-visitor-check@example.com --tier free --password-stdin < /etc/perfect-day/real-visitor.password'

# On the laptop: its diary, then Grafana's copy of the password (GRAFANA_URL and GRAFANA_ADMIN_TOKEN set).
ssh-nuc 'sudo cat /etc/perfect-day/real-visitor.password' | apps/api/.venv/bin/python scripts/grafana/real_visitor_account.py --api https://perfectday-api.andrewlass.com
ssh-nuc 'sudo cat /etc/perfect-day/real-visitor.password' | python3 scripts/grafana/apply.py real-visitor-secret
python3 scripts/grafana/apply.py checks rules dashboards
```

Seeding again changes nothing, except that it agrees to the terms when they ask again: run the seed line in the release that adds a line to `CHANGES` in `apps/api/app/core/agreement.py` (row 133), or the check stops at the agreement. The account's sessions are deleted a week after they expire, like everyone's (the nightly `delete_expired_sessions`).

### What it does not collect

- **Host network traffic.** The network numbers need the host's network namespace, which would put the collector's ports on the home network. Each app's traffic shows in its own spans.
- **Per-container numbers.** There is no Docker socket. Each app's own memory and processor time come from its runtime numbers (the dashboard's "Each app's own process" row).
- **Span-link attributes.** The collector scrubs span attributes but not those on span links. The apps already drop links' attributes before they send, so none arrive.
- **Polling.** The API's `/healthz`, `/readyz` and `/metrics`, the web's `/healthz` (the admin panel's "web answers" check) and beat's 5-minute admin heartbeat task make no traces, so they don't drown real requests.
- **Per-table row counts.** PostgreSQL's numbers leave out `stat_user_tables`: its live row counts would say how many accounts there are.
- **The address a request was made to.** A request's `server.address` is whatever host it asked for, the NUC's LAN address when it comes from the home network: dropped from the apps' own request spans and metrics. Outbound calls keep the host they called.

### Memory

On the NUC (8 GB, shared) the collector is limited to 256 MB (`mem_limit`), and each of api, worker, beat and web uses about 36 MB more with telemetry on, about 140 MB in all. A collector that hits its limit refuses new data first (the apps drop it) and is killed only after that.

```bash
docker stats --no-stream perfect-day-telemetry-1     # the collector, against its 256 MB
docker stats --no-stream                            # every container
free -m; swapon --show                              # available memory and swap
```

**The go rule.** Compare the NUC 24 hours before and after turning it on. Keep it on only if available memory stays above **3 GB** and swap grows by at most **300 MB**. If not, cut in this order, measuring again after each (the dashboards' "The NUC" row shows both):

1. Caddy metrics;
2. Garage metrics;
3. beat's instrumentation;
4. host metrics, down to memory, swap, processor and disk.

The api, worker and PostgreSQL numbers go last. These cuts are changes to `deploy/telemetry/config.alloy` and the apps' setup (the `discovery.relabel "sources"` list in the first two), shipped by a deploy. **If it still doesn't fit, stop and ask Andrew** (turn it off as above); don't accept more swap.

### Stopping the apps with an unreachable collector

An app that is stopped (a deploy, a rollback, `docker compose down`) sends what it still holds first. With the collector or Grafana unreachable that can take about 10 seconds longer for each app. It is not a hang. Docker waits 10 seconds after asking a container to stop, then kills it (SIGKILL), so no app takes longer than that; whatever it hadn't sent by then is dropped.

### Rollback

`50-rollback.sh` goes back to a release without the collector: it removes the collector, takes the three settings out of `app.env` and leaves `grafana.env` where it is, so the next deploy of a release with the collector turns it on again.

## B-PhoneNotices — notices on family's phones

`40-update.sh` adds `VAPID_PRIVATE_KEY` to `app.env` once and keeps it after; there is nothing to set up. The app works out the public half. Without the key, or with an unusable one, the feature is hidden and nothing is sent.

The worker posts to `fcm.googleapis.com`, `jmt17.google.com`, `updates.push.services.mozilla.com` and `*.push.apple.com` on port 443, so the NUC must be able to reach them.

```bash
# The key is there once, 64 characters (prints no secret)
sudo grep -c '^VAPID_PRIVATE_KEY=' /etc/perfect-day/app.env   # 1
sudo python3 /opt/perfect-day/scripts/nuc/lib/envfile.py get /etc/perfect-day/app.env VAPID_PRIVATE_KEY | tr -d '\n' | wc -c   # 64
# Any answer but a timeout means the service can be reached
curl -sS -o /dev/null -m 10 -w '%{http_code}\n' https://web.push.apple.com/
```

In the worker's logs, `push_send_failed` names the service and the status code, never the phone's address. `code` 403 from every service means the key changed; phones turn themselves on again when their owner next opens the app.

**Turn it off for everyone:** set `VAPID_PRIVATE_KEY` to an empty value with `sudo python3 scripts/nuc/lib/envfile.py set /etc/perfect-day/app.env VAPID_PRIVATE_KEY ""` after noting the old value in the password manager, then restart the app containers. `ensure` leaves an existing line alone, so a deploy doesn't bring it back.

## B-Gifs — GIFs in comments

GIFs come from KLIPY, straight to each person's browser; the NUC never calls it. The key is `KLIPY_APP_KEY` in `app.env`. Signed-in people's browsers use it, so it isn't a secret from them, but keep it out of logs and chats. Without a key there is no GIF button, and GIFs in old comments say they can't be shown.

Set or change it (paste the key, Enter; nothing shows while you paste), then restart the app containers:

```bash
read -rsp 'KLIPY key: ' k && printf 'KLIPY_APP_KEY=%s\n' "$k" | sudo python3 /opt/perfect-day/scripts/nuc/lib/envfile.py set-from-stdin /etc/perfect-day/app.env; unset k
sudo grep -c '^KLIPY_APP_KEY=.' /etc/perfect-day/app.env   # 1
```

**Turn it off for everyone:** set it to an empty value the same way (just press Enter), then restart the app containers.

## B-Watchdog — the NUC restarts itself after a hang

Added 2026-12-05 (Andrew's OK) after the NUC froze at 13:17 UTC with nothing in its logs
and stayed frozen until the power was pulled. `sudo ./scripts/nuc/05-watchdog.sh`
(idempotent) sets three layers, for the whole machine, every service on it:

| Layer | Setting | What it catches |
|---|---|---|
| Kernel panic reboots | `kernel.panic = 10` (`/etc/sysctl.d/90-perfect-day-panic.conf`) | A panic, or an oops (`panic_on_oops` is already 1). Before, `kernel.panic` was 0: a panic froze the box for good. |
| Lockups panic | `kernel.softlockup_panic = 1`, `kernel.hardlockup_panic = 1` (same file) | A CPU stuck in the kernel. |
| Hardware watchdog | `iTCO_wdt` loaded early in every boot by `perfect-day-watchdog-module.service` (`/etc/systemd/system/`, enabled into `sysinit.target`), `RuntimeWatchdogSec=60s` (`/etc/systemd/system.conf.d/90-perfect-day-watchdog.conf`) | A kernel too stuck to panic: systemd stops feeding the chipset's timer and the chipset reboots the machine after 60 s. |

A hung task (waiting on a slow disk or the NAS) is deliberately not a panic. The cost of
the rest: a soft lockup that the kernel used to survive (a stuck NAS mount during the 03:00
backup, a graphics driver hiccup) is now a reboot, and so is PID 1 stalling for 60 s while
memory thrashes. Neither loops: the backup and the image build don't re-run at boot.

**Why a unit and not `modules-load.d`:** Ubuntu blacklists `iTCO_wdt`
(`/lib/modprobe.d/blacklist_linux_*.conf`), and `systemd-modules-load` obeys the blacklist.
The first version of this script (2026-12-05) used `/etc/modules-load.d/perfect-day-watchdog.conf`;
on the next reboot the journal said "Module 'iTCO_wdt' is deny-listed (by kmod)" and "Failed to
open any watchdog device before the initial transaction completed", and the box had no
hardware watchdog until it was loaded by hand. `modprobe iTCO_wdt` by name ignores the
blacklist; the unit runs exactly that before `sysinit.target`, and re-running the script
removes the old file.

**Crash test, 2026-12-06 04:58 UTC** (Andrew's OK): `echo c | sudo tee /proc/sysrq-trigger`.
The panic booted kdump's crash kernel (Ubuntu's `kdump-tools` is on), which started saving
kernel memory to `/var/crash/`; that boot's log stops at 04:58:51 mid-dump and the normal boot
starts at 04:59:18, 60 s after the panic: most likely the hardware watchdog, armed before the
crash and not fed in the crash kernel, reset the box (the dump was left `dump-incomplete`).
SSH was back 89 s after the panic; Postgres ran its normal crash recovery; nothing was lost.
So a panic reboots this NUC, and its chipset timer does reset it. With the unit, the crash
kernel also loads the driver and systemd feeds it, so a later dump can finish. kdump writes
`/var/crash/<time>/dump*` readable by every local user: on this shared box, delete a dump you
don't need (`sudo rm -rf /var/crash/<time>`; the test's was deleted).

**After a reboot, check** that systemd opened the timer by itself:
`sudo journalctl -b 0 | grep -iE "watchdog|iTCO"` shows "Using hardware watchdog
/dev/watchdog0" and no "deny-listed"; `systemctl status perfect-day-watchdog-module` is
"active (exited)" or "inactive (dead)" with status 0.

**Reboot check, 2026-12-06 06:17 UTC** (after PR #129 and a re-run of `05-watchdog.sh`): a clean
`sudo reboot` was back in 70 s; the journal showed the unit loading `iTCO_wdt`, then "Using
hardware watchdog /dev/watchdog0 … hardware timeout of 1min", and no "deny-listed". It then
ran three times per boot (each exit 0), being a oneshot without `RemainAfterExit=yes`; harmless,
since a repeat `modprobe` does nothing. Since 2026-12-06 the unit has `RemainAfterExit=yes`, so
it runs once; re-run `sudo ./scripts/nuc/05-watchdog.sh` after a deploy to apply it.

Check it: `sudo wdctl` (Identity iTCO_wdt, Timeout 60 seconds, Timeleft counting down and
refilling; `kernel.nmi_watchdog` is 1, which `hardlockup_panic` needs) and
`systemctl show -p RuntimeWatchdogUSec` (1min). After an unexpected reboot,
`sudo journalctl --list-boots` and `sudo journalctl -b -1 -e` show how the last boot ended.
Undo: delete the unit, its `sysinit.target.wants` link, the systemd and the sysctl file, and reboot. A rebuilt NUC runs the script once after
`00-bootstrap.sh`.

## B-Rollback

**Before going back past the release that reads several calendars (rows 56 and 76, migration 0050):** the release before it can't scan a diary that has ticked another calendar. Turn those scans off first, note which diaries they were, and turn the same ones on again after the next upgrade. Nothing is lost in between.

```sql
UPDATE diaries SET scan_enabled = false
WHERE scan_enabled AND id IN (SELECT diary_id FROM diary_calendar_filters)
RETURNING id;
```

**Before going back past "Just for us" (migration 0067):** the release before it doesn't know that status, and would show such an entry to a viewer who still has its address. Run the downgrade to 0063 first (below, "Migrations are not reverted"): it turns these entries into drafts, never into published ones.

**Before going back past the child's own special days (#333, migration 0074):** the release before it sends the AI titles that give a birth date away, such as "5 months old", when it polishes such an entry. Count them first. If there are any, fix forward instead of going back:

```sql
SELECT count(*) FROM entries WHERE title = title_kept_from_ai;
```

If `40-update.sh` aborts (or you discover a regression after a deploy):

A rollback to a release from before the move to Garage (row 41) is refused, changing
nothing: those releases need MinIO, which is gone. Fix forward instead.

```bash
sudo ./scripts/nuc/50-rollback.sh
```

It goes back exactly one deploy: it checks out the commit in `previous-deployed-sha`, retags the `:previous` images as `:latest`, recreates the app services and Caddy, and waits for `/readyz`. It keeps the current Caddyfile and `app.env`, which follow the hostnames rather than the code. The next `40-update.sh` returns to `main`.

**Migrations are not reverted.** If the older code cannot run on the newer schema, the downgrade must run with the newer image, the only one that has the newer migration files: while it is still `:latest`, run `docker compose --profile nuc run --rm api alembic downgrade <revision>`, where `<revision>` is the newest file in `git ls-tree --name-only <previous sha> apps/api/alembic/versions/`. Then roll back. `downgrade -1` goes back only one migration.

**Rollback does not touch Garage, the photo store.** It recreates only the app services
and Caddy, so Garage stays on whatever version the last deploy gave it. If a Garage update
(a new `dxflrs/garage` tag in `docker-compose.yml`) breaks photos, go back by hand:

1. Usually: revert the bump on `main` (`git revert -m 1 <merge commit>`, PR, CI), then
   `sudo ./scripts/nuc/40-update.sh`. Step 6 pulls the pinned image and recreates Garage.
2. If photos are broken now and can't wait for CI, on the NUC (old tag shown for the
   v2.6.0 update; use the one the bad change replaced):
   ```bash
   cd /opt/perfect-day
   sudo sed -i 's|dxflrs/garage:v2.6.0|dxflrs/garage:v2.5.0|' docker-compose.yml
   sudo docker compose --profile nuc up -d --no-deps --wait --wait-timeout 120 garage
   curl -s https://perfectday-api.andrewlass.com/readyz | jq -r .checks.storage   # expect: ok
   sudo sh -c 'umask 022; git checkout -- docker-compose.yml'
   ```
   The last line puts the committed file back, so the next `git pull` is clean. The
   running container keeps the old version until something recreates Garage, so still do
   step 1, or the next deploy brings the new version back.

Garage data stays readable across this: on 2026-12-06 data written by v2.6.0 read back
byte for byte on v2.5.0 and then on v2.6.0 again (a throwaway volume on the dev PC, the
committed `garage.toml`, SQLite; PR replacing Dependabot #102). Test again before relying
on it for another version pair, and dump the database and check the latest NAS backup
first. A downgrade across a release whose notes list a metadata migration is not safe.

**If `40-update.sh` stops at the migration step,** run `50-rollback.sh` straight away. The database is unchanged (each migration runs in one transaction), but `:latest` already holds the new images, and a reboot would start them on the old schema.

**Rolling back across the hostname change (P-9) does not work:** the code before it only knew the old hostnames. For that deploy the plan is to fix forward.

**Rolling back past the AI-working indicator (row 38, migration 0019) drops queued drafts:** the older worker rejects the new `job_id` argument, and the message is lost. No downgrade is needed, because 0019 only adds a table. If you can wait, let the queue drain first: this count should reach 0 (coalesced redrafts drain within about 10 minutes).

```bash
echo 'SELECT count(*) FROM ai_draft_jobs;' | docker exec -i perfect-day-postgres-1 sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

After rolling back, the older code never touches the table, so what is left in it lists the drafts that were lost. Regenerate those entries, then empty the table:

```bash
echo 'SELECT DISTINCT entry_id FROM ai_draft_jobs;' | docker exec -i perfect-day-postgres-1 sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
echo 'DELETE FROM ai_draft_jobs;' | docker exec -i perfect-day-postgres-1 sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

If rollback also fails, fall back to [B3.5 — Full reinstall](#b35--full-reinstall-when-incremental-cleanup-is-not-working) and restore the latest backup.

---

## Known gaps and flagged issues

See [`design/known-issues.md`](../design/known-issues.md) for the full list of open issues and technical debt.

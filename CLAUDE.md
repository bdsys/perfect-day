# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Claude instructions
* Ignore SAP/Concur specific claude guidance. This is a personal project used to learn how to build a large software system using Claude Code. Practically this means do not use any skills in "mcs network", no Obsidian and no SAP/Concur Wiki or Jira. You should still use MCPs.
* Run make test-all or lesser relevant tests after all changes to make sure the app is still working.
* Before any PR is merged, bring the dev stack up to date and prove it restarts: `make up`, `make migrate`, `make down`, `make up`, `make test-smoke`, `make down` (Andrew, 2026-11-16). Run it after `make test-all` is green, never at the same time: both use the same compose project and ports, and `make test-all`'s e2e step replaces and then removes the dev containers. It tests throwaway databases, so it never migrates the dev database. A change to documentation only (markdown) skips both `make test-all` and this check; CI still has to pass before merge (Andrew, 2026-12-06).
* Tests run in parallel (row 130). Before a full local run, check whether other sessions are running tests (`ListAgents`, `ps`); if so, agree on an order or use `make test TEST_WORKERS=2`. A test must not depend on another test file having run first. A script test must not use fixed ports or names, and needs a `# run-alone:` line if it depends on real seconds. `unrecognized arguments: -n` means the `.venv` is out of date: see `docs/local-dev.md`.

## Backlog

Every piece of work is an item on this repository's `backlog` branch (row 171), shown on the admin panel's Backlog page. Each session starts by showing what comes next. Change it only with the command, from any checkout or cloud session; it pushes by itself, without a pull request:

```bash
python3 scripts/backlog.py list --state ready     # also: show 160, check, brief
python3 scripts/backlog.py set 160 state=live prs+=381 --note "What changed, and what is left."
python3 scripts/backlog.py add "Title" --note "Why, and who asked"
python3 scripts/backlog.py move 164 --after 160   # the order is Andrew's: ask before changing it
```

* Update the item when its state changes, after every merge and after every deploy. States: idea, ready, design, building, waiting (with `waits_on=Andrew` or another item), live (deployed, a check is left), done, dropped. Only Andrew drops an item.
* Name the item in every pull request title, like "(row 160)" or "(rows 156 to 158)", or write "(no row)": the GitHub check "Row in title" fails otherwise (row 172). The page flags an item whose pull request was merged, or went live, after its last update, and one left ready, design, waiting or live for 30 days; it lists the pull requests that said "(no row)".
* **The branch is public.** No personal details, addresses or secrets; the command refuses only the obvious ones.
* "Row N" and "tracker row N" anywhere in this repository mean item N. `POC_PHASE2_TODO.md` and `docs/BACKLOG.md` are archives: don't update them.

## Project Overview

**Core goal:** [`design/00-vision.md`](design/00-vision.md), in Andrew's words. Weigh every design decision against it, and say in the design which part of the goal a choice serves or costs.

**Changes to families' data:** no change waits until Andrew has told people about it (Andrew, 2026-12-24: "Remove that told them rule. We're in active development I can't hold to that rule. Maybe we can try again later when we've launched."). What stays ([`design/08-security-privacy.md`](design/08-security-privacy.md) § Our promise to families): every design says whether it changes how families' data is handled; the public `/ai` and `/privacy` pages are corrected in the same release as the change; and anything new that sends families' data to a third party ships with a way to turn it off, beyond what families agreed to at sign-up.

**Perfect Day** is an automated diary app that synthesizes data from Google Calendar, Google Photos, weather, and Spotify into warm, narrative diary entries using an LLM. Entries are always saved as drafts. A person publishes them, unless the owner set the rule that made the entry to share automatically, 24 hours after a photo is added (row 169, off by default). The LLM must only use facts present in source data — never infer or fabricate emotional states or details.

Primary use case: a parent's diary of their child's life.

## Tech Stack

| Layer | Technology |
|---|---|
| Web frontend | Next.js (React) — SSR required for Open Graph social sharing previews |
| Mobile frontend | Expo (React Native) — iOS and Android; not built yet |
| Backend API | Python, FastAPI |
| Database | PostgreSQL |
| File/photo storage | Garage (`dxflrs/garage`, S3-compatible, self-hosted; replaced MinIO on 2026-11-18, tracker row 41) — use the S3 API for portability to AWS S3 |
| LLM | Anthropic Claude (Opus/Sonnet preferred); Gemini as fallback. Optional, switched (row 28, off by default): Andrew's local LiteLLM gateway (laptop GPU) tried first; see `design/04-llm-integration.md` § Local AI gateway |
| Auth | Google OAuth, email+password; Facebook OAuth planned, not built |

## Infrastructure

- Self-hosted Intel NUC (4-core x86 1.85GHz, 8GB RAM) — shared with other services, resource-constrained
- Network edge: Cloudflare (public TLS via Universal SSL, edge WAF, DDoS, residential IP hidden) in front of FortiGate 7.2+ (CF↔origin TLS termination via Cloudflare Origin Certificate, host-based routing, FortiGate WAF/IPS). FortiGate forwards plain HTTP to NUC on the home LAN.
- Domains (P-9, 2026-11-16): `perfectday.andrewlass.com` (web), `perfectday-api.andrewlass.com` (API), `perfectday-media.andrewlass.com` (DNS only, unused). Every public name has exactly one label before `andrewlass.com`: Cloudflare's free Universal SSL does not cover deeper names, so `api.perfectday.andrewlass.com` would not work. Setup: `deploy/cloudflare.md`, `deploy/nuc.md`
- Hybrid deployment supported: fully self-hosted on NUC, or NUC + cloud offload for LLM/heavy processing

## Core Data Model

Key entities (full schema: `design/02-data-model.md`):
- **User** — includes `subscription_tier`, `stripe_customer_id` (placeholder), `notification_preferences`
- **Diary** — owned by a User; 1, 2 or 4 per owner on Free, Plus or Family (`apps/api/app/services/tier.py`); has `scan_interval_minutes` (default 60)
- **DiaryPermission** — links a User to a Diary with `view` or `edit` role
- **Entry** — belongs to a Diary; has `status: draft | published`; contains narrative body, photos, date, title, location, weather (optional), music (optional)
- **Event** — raw calendar/photo/location data attached to an Entry
- **Photo** — stored in the S3 object store (Garage); linked to Entry; contains EXIF/location metadata
- **OAuthToken** — per-user per-provider (Google Calendar scope, Google Photos scope stored separately to handle partial grants)
- **ScanJob** — per-diary scan scheduling state, last scan timestamp, backfill cursor

## Key Architectural Constraints

**Auth & tokens:**
- JWT with refresh tokens — stateless, works across Next.js and Expo
- Expo must use `expo-secure-store` for token storage (not AsyncStorage)
- Google OAuth partial grant handling: Calendar and Photos use separate scopes; app must degrade gracefully if one is denied (e.g., still scan Calendar if Photos is denied)

**LLM integration:**
- Backend calls LLM; result is always stored as a `draft` Entry
- Prompt must include only facts from source data — no emotional inference
- Drafts surface in web/mobile UI for review before publish. Only a rule set to "Share automatically" publishes without that (`apps/api/app/services/self_share.py`, the one place that decides)

**Scan worker:**
- Background job per diary, configurable interval (default 1 hour)
- Handles Google Calendar and Photos API rate limits with exponential backoff
- Failed scans are logged and retried — not silently skipped
- Backfill mode: pull historical data and generate past entries

**Photo storage:**
- Photos are of a child — treat as sensitive personal data
- Encryption at rest is required: the app encrypts every object before it reaches the store, so the store only ever holds ciphertext
- Data deletion flow must cascade: diary deletion removes entries, photos, scan state; account deletion removes all diaries and user data

**Entitlement/tier checks:**
- Entry creation (auto and manual) must check tier limits before proceeding
- Backend enforces tier gating — not just the frontend
- Working tier model: **Free / Plus / Family** — see `COMPETITION.md` for the full feature matrix. The archived Free/Tier 1/Tier 2 table in `docs/archive/OPUS_INITIAL_PLAN.md` is superseded.
- Free tier: 1 diary, unlimited manual entries, **5 AI auto-generated drafts per month**

## Competitive positioning

The primary competitor is Day One (`dayoneapp.com`). Perfect Day's core differentiator is that AI *generates* diary entries from a user's real life data (Calendar, Photos, weather, music) — not assists the user in writing them. See `COMPETITION.md` for: Day One pricing snapshot, where they're weak, our tier model, and a parity tracker covering AI differentiators (AI-1..AI-7), UX table stakes (P-1..P-7), premium content types (C-1..C-4), ambient capture integrations (I-1..I-5), and export/physical products (X-1..X-4).

**Notifications:**
- Email, through Resend, is live (tracker row 127; `design/07-notifications.md` § Email): confirm your email, password reset, the weekly round-up. Expo push waits for the mobile app, which isn't built
- Notification preferences stored per user and respected before sending

## Scope and status

The first build (sign-in, diaries and entries, Calendar scan, AI drafts, review and publish) is live, and so are photos, weather, sharing, email and plan limits. Per-feature status: `design/09-poc-scope.md`. What is planned and what is left: § Backlog.

Not built: Spotify enrichment, the mobile (Expo) app, export (PDF/JPG/PNG), Stripe billing.

## NUC operations (production, since 2026-11-16)

- Runbook: `deploy/nuc-ops.md`. Edge (Cloudflare, FortiGate): `deploy/cloudflare.md`, `deploy/nuc.md`.
- Deploy `main`: on the NUC, `cd /opt/perfect-day && sudo ./scripts/nuc/40-update.sh`. It builds the images on the NUC (there is no registry yet, PoC 25.4), keeps the running ones as `:previous`, migrates, restarts and smoke-tests. `sudo ./scripts/nuc/50-rollback.sh` goes back one deploy.
- Change hostnames, the Google client or the DDNS token in place with `sudo ./scripts/nuc/15-update-config.sh` (`--google-client <json>`, `--ddns-credentials`). **Never re-run `10-secrets.sh` on a NUC with data:** it rewrites the whole `app.env` from its template, so hostnames, the Google client and every setting changed in place since go back to the template. It keeps the generated secrets (`MASTER_SECRET`, which encrypts stored photos and Google tokens, among them) and the storage address. A setting a newer release needs is added by `40-update.sh` through `scripts/nuc/lib/envfile.py ensure`.
- Logs (row 115): our containers and the NUC's own lines go to Fluent Bit and the `perfectday_logs` database, kept `LOG_RETENTION_DAYS` (90); read them on the admin panel's Logs page. The NUC loads `docker-compose.nuc.yml` through `COMPOSE_FILE` in `app.env`. Runbook `deploy/nuc-ops.md` § B-Logs.
- Admin commands against production: `sudo ./scripts/admin.sh …` on the NUC (`scripts/ADMIN_CLI.md`). The admin panel (row 62) is `http://<NUC address>:8081`, home network only; runbook `deploy/nuc-ops.md` § B-Admin.
- Photos are in Garage; `S3_ENDPOINT_URL` in `app.env` names the store, and deploys fail if `/readyz` does not report `storage: ok`. The move from MinIO (2026-11-18) and how to move again: `deploy/nuc-ops.md` § B-Storage.
- The NUC restarts itself after a hang (`scripts/nuc/05-watchdog.sh`, tracker row 88): panics reboot after 10 s, and the chipset watchdog, loaded at boot by `perfect-day-watchdog-module.service`, resets a frozen box after 60 s. Crash-tested 2026-12-06. kdump is on: delete dumps in `/var/crash/` (readable by every local user). Runbook § B-Watchdog.
- Nightly encrypted backups (database, photos, `/etc/perfect-day/`) go to the NAS at 03:00 Pacific (11:00 UTC in winter, 10:00 in summer); status in `/var/log/perfect-day/status/backup-status.json` (old path symlinked; the admin panel reads the folder), restore and drill in `deploy/nuc-ops.md` § B7 (tracker row 36). Before a big change, still dump the database to `/var/backups/perfect-day/` with `umask 077` inside the command (`sudo sh -c 'umask 077; …'`), never on its own line: the app runs as uid 10001, and a leftover 077 survives sudo (deploy scripts set 022 since PR #128; `deploy/nuc-ops.md` § B-Update).

## Development Notes

- Original product brief and open architectural questions archived at `docs/archive/OPUS_INITIAL_PLAN.md`
- Commands (all in the `Makefile`; details in `docs/local-dev.md`): `make bootstrap` for first-time setup; `make up` / `make down` for the full stack in Docker; `make infra`, then `make api`, `make worker`, `make beat` and `make web` for hot reload; `make lint`; `make typecheck`; `make test-fast` (API unit tests); `make test` (API unit and integration); `make test-web` (Jest); `make test-all` (lint, script tests, typecheck, API, web and e2e; not `test-live` or `test-smoke`)

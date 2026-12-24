# Architecture

## Components and connections

```
                ┌──────────────────────────────────────────────┐
                │            Internet / End Users              │
                └────────────────┬─────────────────────────────┘
                                 │ TLS #1 (Cloudflare Universal SSL)
                  ┌──────────────┴─────────────────┐
                  │   Cloudflare edge              │
                  │   (public TLS, WAF, DDoS,      │
                  │    bot filter, IP hidden)       │
                  └──────────────┬─────────────────┘
                                 │ TLS #2 (Cloudflare Origin Certificate)
                  ┌──────────────┴─────────────────┐
                  │   FortiGate edge               │
                  │   (CF↔origin TLS termination,  │
                  │    WAF/IPS, vhost routing)      │
                  └──┬─────────────────┬───────────┘
                     │ plain HTTP      │ plain HTTP
       perfectday.andrewlass.com  perfectday-api.andrewlass.com
                     │                 │
        ┌────────────▼──┐    ┌─────────▼────────────┐
        │ Next.js (web) │    │ FastAPI (API)        │◄──── Expo (mobile)
        │ SSR for OG    │    │ /auth /diaries /...  │      HTTPS + JWT
        └───────────────┘    └─┬─────────┬─────────┬┘      (expo-secure-store)
                               │         │         │
                  ┌────────────┘         │         │
                  │                      │         │
          ┌───────▼──────┐       ┌───────▼──────┐  │
          │ PostgreSQL   │       │ Garage (S3)  │  │
          │ relational   │       │ photos, enc. │  │
          └──────────────┘       └──────────────┘  │
                  ▲                                │
                  │                                │
          ┌───────┴────────────┐           ┌───────▼──────┐
          │ Celery worker      │           │ Redis        │
          │ - per-diary scans  │◄──────────┤ Celery broker│
          │ - LLM draft jobs   │           │ + result back│
          └─┬───────────┬──────┘           └──────────────┘
            │           │  AI calls, tried in this order
            │           │  (the API makes them too, for "Generate rules with AI")
            ▼           │
      Google APIs       ├──────────────────────────────┐   1. only when switched on
      (Calendar,        │                              ▼
       Photos)          │             ┌─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ┐
                        │             │ LLM gateway   OPTIONAL, SWITCHED │
                        │               LiteLLM (llm-hub), same NUC
                        │             │ model "perfect-day"              │
                        │               → laptop GPU only (Ollama)
                        │             │ off by default; admin panel      │
                        │               switch; on llm-hub's network
                        │             │ llm-hub-clients (PD attaches)    │
                        │             └─ ─ ─ ─ ─ ─ ─ ─ ─┬─ ─ ─ ─ ─ ─ ─ ─ ┘
                        │                               │ any failure, at once
                        ▼                               ▼
                 ┌───────────────────────────────────────────────┐
                 │ Cloud LLM APIs (HTTPS)                        │
                 │ 2. Anthropic Claude   3. Gemini               │
                 └───────────────────────────────────────────────┘

 ┌──────────────────────────────────────────────────────────────────────┐
 │ Logs (NUC only; rows 115, 117)                                       │
 │ every container above ──fluentd log driver──► Fluent Bit             │
 │ NUC journal (kernel, our units) ────────────► Fluent Bit             │
 │ Fluent Bit ──► PostgreSQL `perfectday_logs` ◄── admin panel (Logs)   │
 │ The whole path: § Logs path below.                                   │
 └──────────────────────────────────────────────────────────────────────┘
```

The same picture in Mermaid. The dashed box and dashed arrows are the **optional, switched** part: with the switch off, or the gateway not set up, nothing ever goes that way.

```mermaid
flowchart TD
    users["Internet / end users"] -->|"TLS 1"| cf["Cloudflare edge<br/>public TLS, WAF, DDoS"]
    cf -->|"TLS 2"| fg["FortiGate edge<br/>WAF/IPS, vhost routing"]
    fg -->|"perfectday.andrewlass.com"| web["Next.js web<br/>SSR for OG"]
    fg -->|"perfectday-api.andrewlass.com"| api["FastAPI API"]
    mobile["Expo mobile"] -->|"HTTPS + JWT"| api
    web --> api
    api --> pg[("PostgreSQL")]
    api --> s3[("Garage S3<br/>encrypted photos")]
    api --> redis[("Redis<br/>Celery broker")]
    redis --> worker["Celery worker<br/>scans, LLM drafts"]
    worker --> pg
    worker --> s3
    worker --> google["Google APIs<br/>Calendar, Photos"]
    admin["Admin panel<br/>home network only"] -->|"gateway on/off switch"| pg

    subgraph logs["Logs, NUC only"]
        fb["Fluent Bit<br/>logs container"]
        logsdb[("perfectday_logs<br/>log_lines, 90 days")]
        fb --> logsdb
    end
    api -->|"fluentd log driver"| fb
    worker -->|"fluentd log driver"| fb
    web -->|"fluentd log driver"| fb
    admin -->|"Logs page, Needs attention"| logsdb

    subgraph ai["AI calls, tried in this order"]
        gw["First: LLM gateway<br/>OPTIONAL, SWITCHED, off by default<br/>LiteLLM on the same NUC<br/>model perfect-day, laptop GPU only"]
        anthropic["Second: Anthropic Claude"]
        gemini["Third: Gemini"]
        gw -.->|"any failure, at once"| anthropic
        anthropic -->|"API error"| gemini
    end

    worker -.->|"only when switched on"| gw
    api -.->|"rule suggestions, only when switched on"| gw
    worker --> anthropic
    api --> anthropic

    classDef optional stroke-dasharray: 6 4;
    class gw optional;
```

**The LLM gateway (optional, switched; tracker row 28, 2026-12-06).** Andrew's own LiteLLM router, from his separate llm-hub project on the same NUC, answering with a model on his laptop's GPU. It ships **off**: it is used only when it is set up (`LLM_GATEWAY_URL`, `LLM_GATEWAY_KEY`), the admin panel's switch is on, and a check in the last 30 minutes found only laptop models behind it. It goes first; anything wrong with its answer goes straight on to Claude, so the diary never depends on it. How it works, the switch and every fall-through: [`04-llm-integration.md`](04-llm-integration.md) § Local AI gateway. Running it: [`deploy/nuc-ops.md`](../deploy/nuc-ops.md) § B-LocalAI.

## Logs path (NUC only; rows 115, 117, 119)

Every line our containers print, and the NUC's own lines that are ours, go to **Fluent Bit** (the `logs` container), which files them in **`perfectday_logs`**, a database of its own on the NUC's PostgreSQL. The admin panel reads them (Logs page, Needs attention). Nothing leaves the NUC. Production only: `docker-compose.nuc.yml` adds it, and the NUC loads that file through `COMPOSE_FILE` in `app.env`. Dev and CI keep Docker's own log files.

```
 ┌─────────────────────────────────────────┐   ┌───────────────────────────────┐
 │ Our containers: api worker beat web     │   │ NUC journal (systemd)         │
 │ admin edge postgres redis garage        │   │ kernel, Perfect Day's units,  │
 │ cloudflare-ddns                         │   │ docker/containerd warnings+   │
 └──────────────────┬──────────────────────┘   └────────────────┬──────────────┘
                    │ Docker's fluentd log driver               │ systemd input
                    │ 127.0.0.1:24224, async,                   │ (cursor kept)
                    │ ≤10,000 lines held per container          │
                    ▼                                           ▼
 ┌─────────────────────────────────────────────────────────────────────────────┐
 │ Fluent Bit (`logs` container, 128 MB)                                       │
 │ 1. multiline: a Python traceback becomes one entry (containers only; each   │
 │    container's stderr has its own stream, so a stdout line never cuts one,  │
 │    row 131)                                                                 │
 │ 2. Lua filter (perfect-day.lua): keep Perfect Day's lines only, set         │
 │    service and severity, drop lines a "Don't keep" rule matches   ◄─────────┼──┐
 │ 3. pgsql output as pd_log_writer; waits on disk (≤512 MB) if the            │  │
 │    database is down                                                         │  │
 └──────────────────────────────────┬──────────────────────────────────────────┘  │
                                    │ insert                                      │
                                    ▼                                             │
 ┌─────────────────────────────────────────────────────────────────────────────┐  │
 │ PostgreSQL `perfectday_logs`.`log_lines` (not backed up)                    │  │
 └───────────┬─────────────────────────────────────────────┬───────────────────┘  │
             │ select (pd_log_reader)                      │ delete               │
             ▼                                             │ (pd_log_pruner)      │
 ┌────────────────────────────────────────┐   ┌────────────┴───────────────────┐  │
 │ Admin panel (home network only)        │   │ Worker, run by beat            │  │
 │ - Logs page, live refresh, side panel  │   │ - prune_logs: older than       │  │
 │ - Needs attention: errors in the last  │   │   LOG_RETENTION_DAYS, 04:30 UTC│  │
 │   24 hours, minus "Don't count" rules  │   │ - delete_dropped: lines a      │  │
 │ - Log rules page: rules in the app     │   │   "Don't keep" rule matches,   │  │
 │   database (`log_rules`)               │   │   every 15 minutes             │  │
 │ - health watch every 60 s → Redis      │   └────────────────────────────────┘  │
 │   `admin:health` ("since" times)       │                                       │
 └───────────────────┬────────────────────┘                                       │
                     │ writes rules.tsv on the `log_rules` volume;                │
                     │ Fluent Bit rereads it at most every 60 s                   │
                     └────────────────────────────────────────────────────────────┘
```

```mermaid
flowchart TD
    containers["Our containers<br/>api, worker, beat, web, admin, edge,<br/>postgres, redis, garage, cloudflare-ddns"]
    journal["NUC journal<br/>kernel, our systemd units,<br/>docker and containerd warnings"]

    subgraph fbc["Fluent Bit, logs container"]
        ml["multiline<br/>traceback = one entry<br/>stderr its own stream"]
        lua["Lua filter<br/>ours only, service, severity,<br/>Don't keep rules"]
        out["pgsql output<br/>disk buffer if the database is down"]
        ml --> lua --> out
    end

    containers -->|"fluentd log driver, 127.0.0.1:24224"| ml
    journal -->|"systemd input"| lua
    out -->|"insert, pd_log_writer"| logsdb[("perfectday_logs<br/>log_lines<br/>not backed up")]

    admin["Admin panel<br/>Logs page, Needs attention, Log rules"]
    logsdb -->|"select, pd_log_reader"| admin
    admin -->|"rules.tsv, log_rules volume, reread every 60 s"| lua
    admin -->|"health watch every 60 s"| redis[("Redis<br/>admin:health")]
    admin -->|"rules"| appdb[("App database<br/>log_rules")]

    beat["Celery beat"] --> worker["Worker"]
    worker -->|"prune_logs nightly, delete_dropped every 15 min<br/>pd_log_pruner"| logsdb

    drill["Restore drill containers and<br/>the backup's photo export<br/>docker-compose.yml only, row 119"] -.->|"never"| ml
    fbself["Fluent Bit's own lines"] -.->|"json-file, not to itself"| local["Docker's local log file"]
```

- **What is kept, who can read it, and why it is not in the journal:** [`08-security-privacy.md`](08-security-privacy.md) § Collected logs. Table layout: [`02-data-model.md`](02-data-model.md) § The logs database and `log_rules`.
- **What never goes through it:** Fluent Bit's own lines (a json-file log, it can't send to itself); the restore drill's throwaway containers; and the nightly backup's one-off photo export container. Since row 119 (2026-12-17) those load `docker-compose.yml` alone (`drill.sh`, `restore.sh --into`, `pd_compose_local_logs` in `scripts/nuc/lib/backup.sh`), so they keep Docker's local logs, removed with them. Before, the photo stream (the whole bucket) filled Docker's log buffer: about 6,000 "Buffer full" errors and a false alarm after every backup and drill. Rule for new scripts: a one-off container whose output is a data stream loads `docker-compose.yml` alone; never `up` that way, or a service loses its logging.
- **If Fluent Bit is down:** Docker holds up to 10,000 lines per container in memory and retries; past that it drops new lines and logs "Buffer full" to docker.service. The app keeps running either way (`fluentd-async`). The home page's Needs attention says when no line has arrived for 15 minutes.
- **Running it:** [`deploy/nuc-ops.md`](../deploy/nuc-ops.md) § B-Logs. Design: `docs/superpowers/specs/2026-12-16-admin-logs-design.md` (row 115), `docs/superpowers/specs/2026-12-17-admin-logs-followups-design.md` (row 117).

On the home-lab deployment the edge is Cloudflare (public TLS, edge WAF, DDoS protection) in front of FortiGate 7.2+ (CF↔origin TLS termination via Cloudflare Origin Certificate, WAF/IPS, host-based routing) — see [`deploy/nuc.md`](../deploy/nuc.md).

## Deployment targets

Three deployment targets are supported. The application code does not depend on the choice.

- **Single-host home-lab** — Docker Compose on one machine; FortiGate or similar at the edge. See [`deploy/nuc.md`](../deploy/nuc.md) for NUC-specific resource budget, edge config, and known limitations.
- **Cloud VPS / managed services** — Docker Compose on a VPS, or managed Postgres/Redis + container runtime (ECS, Fly, Render, Railway). See [`deploy/cloud.md`](../deploy/cloud.md) (TBD when a target is selected).
- **Hybrid (NUC + Hetzner CX21)** — NUC retains canonical Postgres, Redis, Celery worker, and `master_secret`; a Hetzner CX21 cloud VPS hosts Caddy, FastAPI public ingress, Next.js SSR, and a Postgres streaming read-replica. Photos are stored in Cloudflare R2. A WireGuard tunnel connects the two hosts. The CX21 serves reads when the NUC is unreachable (degraded read-only mode); writes require an explicit operator runbook to promote the replica. See [`deploy/hybrid.md`](../deploy/hybrid.md) for topology, setup, degraded-mode contract, escalation runbook, and cost (~€6–8/mo).

## Decisions locked

- **Worker layout (A3):** Celery + Redis. Separate worker process, Redis as broker and result backend. Tasks: scan jobs, LLM draft generation, photo ingestion, notification dispatch.
  - Worker layout is portable; switching to a Postgres-backed queue (`arq`) is a future option if Redis becomes operationally undesirable.
- **Hybrid topology:** in hybrid mode, the Celery worker and beat stay on the NUC (they require Postgres write access and the photo DEK-unwrap path). The CX21 hosts only the API public ingress, Next.js, and the Postgres read-replica. `master_secret` stays on the NUC in default mode; it is temporarily on CX21 only during an operator-triggered promotion. See [`deploy/hybrid.md`](../deploy/hybrid.md).
- **Web/API topology (B2):** Two subdomains.
  - `perfectday.andrewlass.com` → Next.js
  - `perfectday-api.andrewlass.com` → FastAPI
  - TLS termination and CORS allowlist at the edge proxy. Mobile uses the API subdomain directly.
  - **CORS policy:** Public TLS terminates at Cloudflare; FortiGate terminates the CF↔origin hop and enforces CORS. Production CORS allowlist is exact-match origins only (`perfectday.andrewlass.com`, `perfectday-api.andrewlass.com`). Expo dev tunnel (`*.exp.direct`, `*.expo.dev`) is added to the allowlist **only when `ENV=development`**. This must be enforced in code — a misconfigured dev tunnel in a production CORS allowlist would allow any Expo app to make cross-origin API calls. Never deploy with `ENV=development` to the production host.
- **LLM placement (C1):** FastAPI/Celery worker calls cloud LLM (Anthropic Claude primary, Gemini fallback) directly over HTTPS. No cloud-side processing service for PoC. Future migration path to a Lambda/Cloud Run shim is left open.
- **LLM gateway first, cloud direct as backup (row 28, Andrew, 2026-12-06):** not "every call through a gateway". The gateway is a third provider placed before the two direct ones, behind a switch, so turning it off puts the app back exactly where it was. Cloud fallback stays in the app, never in the gateway: the gateway route would lose Claude's settings (thinking, the refusal fallback, the cut-off checks, token counts), and a gateway-side cloud fallback would send a family's calendar text to a model nobody chose. Andrew's reason for building it now while it is off: local models and his hardware are not good enough yet; the code waits for them.

## Flow notes

- **Web ↔ API:** SSR fetches use a server-side HTTP client; browser-side fetches use the same API. JWT in `Authorization: Bearer`.
- **Expo ↔ API:** Same JWT scheme. Tokens in `expo-secure-store`.
- **API ↔ Postgres:** all relational data.
- **API ↔ Garage (S3):** boto3 S3 client. Photo delivery and uploads both go through the API (encrypt or decrypt and stream); no signed URLs. Garage replaced MinIO on 2026-11-18 (tracker row 41).
- **Worker ↔ Google APIs:** stored per-user OAuth refresh tokens (encrypted at rest — see [08-security-privacy.md](08-security-privacy.md)).
- **Worker ↔ LLM:** outbound HTTPS to Anthropic. Retries and backoff handled inside the Celery task.
- **Containers and the NUC journal → Fluent Bit → `perfectday_logs` (NUC only):** Docker's fluentd log driver to `127.0.0.1:24224`, then the pgsql output; the admin panel reads, the worker prunes. See § Logs path.
- **Worker and API ↔ LLM gateway (optional, switched):** plain HTTP inside the NUC, to `http://litellm:4000/v1` on `llm-hub-clients`, a Docker network **llm-hub owns**, with only LiteLLM on it from llm-hub. Perfect Day is only a user of the gateway, and the gateway is independent (Andrew, 2026-12-06): Perfect Day's compose file never names that network, and `scripts/nuc/llm-gateway-attach.sh` joins Perfect Day's own `api` and `worker` to it at run time (after each deploy and rollback, and every 10 minutes), only when the gateway is set up and the network exists. So neither project needs the other to start, and neither can reach anything else of the other's. The admin container never holds the gateway key.

## Deferred / out-of-scope for PoC architecture

- Notification delivery path — see [07-notifications.md](07-notifications.md).
- Stripe / subscription enforcement — placeholder field only.
- Observability — logs are built (§ Logs path, on the NUC; not Grafana Cloud Loki). Errors, metrics, dashboards and alerts are still the plan in [design/observability.md](observability.md).

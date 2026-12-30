# Cloudflare Setup

How Perfect Day uses Cloudflare, as configured and verified on 2026-11-16 (PoC 25.6, finding P-9
in [`design/code-review-2026-11.md`](../design/code-review-2026-11.md)). The FortiGate side is in
[`deploy/nuc.md` § FortiGate Virtual Server setup](nuc.md#fortigate-virtual-server-setup).

---

## What Cloudflare is used for

| Use | Deployment target | Cost |
|---|---|---|
| Authoritative DNS for the whole `andrewlass.com` zone | All | Free |
| DDNS: keeps the A records on the Comcast dynamic WAN IP | NUC | Free |
| **Proxy (orange cloud):** public TLS via Universal SSL; hides the home WAN IP | NUC | Free |
| Origin Certificate for the Cloudflare→FortiGate TLS hop | NUC | Free |
| R2 object storage for encrypted photo chunks | Hybrid (NUC + CX21) | Free at PoC scale |

---

## Section 1 — Zone and hostnames

The whole `andrewlass.com` zone is on Cloudflare (nameservers `*.ns.cloudflare.com`); GoDaddy is
only the registrar. Other sites share the zone (`andrewlass.com` and `www` are served elsewhere),
so zone-wide settings affect them too.

**Every public name has exactly one label before `andrewlass.com`.** Cloudflare's free Universal
SSL covers "the root domain … and first-level subdomains" only; deeper names "will not serve a
valid certificate"
([Cloudflare](https://developers.cloudflare.com/ssl/edge-certificates/universal-ssl/limitations/)).
The original `diary.perfectday.andrewlass.com` names were two levels deep and never worked.
**One exception:** `www.perfectday.andrewlass.com`, which a Worker serves with a certificate of its own ([below](#www-a-redirect-worker)).

### DNS records

| Name | Type | Content | Proxy | TTL | Used for |
|---|---|---|---|---|---|
| `perfectday` | A | home WAN IP | **Proxied** | Auto | Web (Next.js) |
| `perfectday-api` | A | home WAN IP | **Proxied** | Auto | API (FastAPI) |
| `perfectday-media` | A | home WAN IP | **Proxied** | Auto | Unused: photos go through the API (S-7); kept for a possible media host |

- Proxied records always use TTL Auto (300 s); it cannot be changed
  ([Cloudflare](https://developers.cloudflare.com/dns/proxy-status/)).
- With the proxy on, `dig` returns Cloudflare's IPs (104.21.x.x, 172.67.x.x), never the WAN IP.
- The old `diary.perfectday`, `api.diary.perfectday` and `media.diary.perfectday` records are to be
  deleted once the app is deployed on the new names.

### www: a redirect Worker

`www.perfectday.andrewlass.com` sends people to `https://perfectday.andrewlass.com`, keeping the path (Andrew, 2026-12-23). A plain DNS record would show a certificate error, because the name is two levels deep. A Worker's Custom Domain gets "an Advanced Certificate on your target zone for your target hostname" ([Cloudflare](https://developers.cloudflare.com/workers/configuration/routing/custom-domains/)), also on the Free plan: `preview.www.andrewlass.com` already worked this way.

- **Worker:** `perfectday-www-redirect`, made through the API on 2026-12-23. Its `workers.dev` address is off. It stores and logs nothing.
- **DNS:** Cloudflare made the record and manages it. Don't add one by hand; the DDNS updater doesn't touch it.
- **Remove it:** Workers & Pages → `perfectday-www-redirect` → Settings → Domains & Routes, remove the domain, then delete the Worker.
- **With the new domain** (tracker row 137), point it at the new address.

```js
export default {
  fetch(request) {
    const url = new URL(request.url)
    return new Response(null, {
      status: 301,
      headers: {
        Location: 'https://perfectday.andrewlass.com' + url.pathname + url.search,
        'Cache-Control': 'public, max-age=3600',
        'Referrer-Policy': 'no-referrer',
      },
    })
  },
}
```

### SSL/TLS settings

- **Encryption mode: Full (strict)** (SSL/TLS → Overview). It is zone-wide. Do not change it: other
  sites share the zone. To change it for our names only, use a Configuration Rule
  ([Cloudflare](https://developers.cloudflare.com/ssl/origin-configuration/ssl-modes/)).
- **Edge certificate:** the Universal SSL certificate for `andrewlass.com, *.andrewlass.com`
  (Google Trust Services) covers all three names. Nothing to configure.
- **Origin certificate:** `*.andrewlass.com, andrewlass.com`, installed on the FortiGate.
  **Expires 2027-11-16.** See Section 4.

---

## Section 2 — DDNS (dynamic Comcast IP)

The NUC has a Comcast residential connection with a dynamic public IPv4. The A records above must
follow it. The updater is the `cloudflare-ddns` service in `docker-compose.yml`
(`timothyjmiller/cloudflare-ddns`, `nuc` profile). Background and alternatives:
[`design/dns-and-email.md`](../design/dns-and-email.md) § Dynamic DNS.

### Step 2.1 — API token and zone ID

- **API token:** My Profile → API Tokens → Create Token → "Edit zone DNS" template. Zone Resources:
  Include → Specific zone → `andrewlass.com`. Permission `Zone.DNS:Edit` only. It is shown once;
  store it in your password manager. A token scoped to the zone covers every record in it.
  New tokens start with `cfut_` ([token formats](https://developers.cloudflare.com/fundamentals/api/get-started/token-formats/)).
  **Not the Global API Key** (it starts with `cfk_`, and is under "API Keys" on the same page):
  the updater rejects it with error 9109 "Invalid access token", and it can do anything on the
  account. `15-update-config.sh` refuses it.
- **Zone ID:** the zone's Overview page, right sidebar. Not a secret.

### Step 2.2 — The config file on the NUC

`sudo ./scripts/nuc/10-secrets.sh` writes `/etc/perfect-day/cloudflare-ddns.config.json`
(mode 0600) when you give it the token and zone ID. It contains:

```json
{
  "cloudflare": [
    {
      "authentication": { "api_token": "<token>" },
      "zone_id": "<zone id>",
      "subdomains": ["perfectday", "perfectday-api", "perfectday-media"],
      "proxied": true
    }
  ],
  "a": true,
  "aaaa": false,
  "purgeUnknownRecords": false,
  "ttl": 300
}
```

- **`subdomains`:** the container adds the zone name, so `perfectday` means
  `perfectday.andrewlass.com`.
- **`proxied` must be `true`.** Until 2026-11-16 the script wrote `false`. If the updater applies
  that, it switches the records to DNS only: browsers then connect straight to the FortiGate, get the
  Origin certificate (not publicly trusted) and fail, and the home WAN IP is public.

To set the token and zone ID on a running NUC without regenerating the other secrets, run
`sudo ./scripts/nuc/15-update-config.sh --ddns-credentials` (it asks for both, hides the token,
and checks their format), then `docker compose --profile nuc up -d --force-recreate cloudflare-ddns`.
Never re-run `10-secrets.sh` on a NUC with data: it regenerates `MASTER_SECRET`.

### Step 2.3 — Verify

```bash
docker compose --profile nuc ps cloudflare-ddns
docker compose --profile nuc logs cloudflare-ddns --tail=30
# Expect: updates or "unchanged" for perfectday, perfectday-api, perfectday-media
```

`dig` shows Cloudflare's IPs, not the WAN IP. To check the origin IP, compare the record's
Content in the Cloudflare dashboard with `curl https://api.ipify.org` run on the NUC, and check the
records still show the orange cloud.

### Failure mode

If the WAN IP changes and the updater fails, Cloudflare forwards to a stale address and the site
is unreachable (error 521/522). See `design/observability.md` for the IP-mismatch check.

---

## Section 3 — R2 photo storage (hybrid deployment only)

R2 is only used in the [hybrid deployment](hybrid.md) (NUC + Hetzner CX21).
In NUC-only mode, photos are stored in local Garage. Skip this section unless
you are setting up the hybrid topology.

### Background

In hybrid mode, the Hetzner CX21 cloud edge serves photos to end users.
Garage on the NUC is not publicly reachable in hybrid mode (only accessible
over WireGuard). Cloudflare R2 is S3-compatible object storage with **$0
egress fees**, which makes it the right choice for photo serving from a
cloud edge. See [`deploy/hybrid.md`](hybrid.md) § R2 photo storage for the
full architecture.

### Step 3.1 — Create an R2 bucket

In the Cloudflare dashboard:

1. **R2 → Create bucket**
2. Name: `perfectday-photos` (or similar)
3. Location: Auto (or pick a region closest to your users)
4. Public access: **Disabled** (all reads are proxied through the API —
   see `design/08-security-privacy.md` § Object store access controls)

### Step 3.2 — Create an R2 API token

1. **R2 → Manage R2 API Tokens → Create API Token**
2. Permissions: **Object Read & Write** on the `perfectday-photos` bucket only.
   Do not grant admin or bucket-level permissions.
3. Copy the **Access Key ID** and **Secret Access Key** — shown only once.
4. Store both in the sops-encrypted secrets file on the NUC and CX21
   (see `design/secrets.md` — entries `r2_access_key` and `r2_secret_key`).

### Step 3.3 — Configure the application

The R2 endpoint URL is:
```
https://<account-id>.r2.cloudflarestorage.com
```

Account ID is in the Cloudflare dashboard → right sidebar.

In your environment config (`.env.production` or sops YAML):

```env
S3_ENDPOINT_URL=https://<account-id>.r2.cloudflarestorage.com
S3_ACCESS_KEY_ID=<r2-access-key>
S3_SECRET_ACCESS_KEY=<r2-secret-key>
S3_BUCKET_NAME=perfectday-photos
S3_REGION=auto
```

The application already uses `boto3` with `endpoint_url` — this is a config
swap. No code change required. See [`deploy/hybrid.md`](hybrid.md) § R2 photo
storage for the boto3 config block.

### Step 3.4 — Verify R2 is working

```bash
# From the NUC or CX21 — upload a test object:
aws s3 cp /tmp/test.txt s3://perfectday-photos/test.txt \
  --endpoint-url https://<account-id>.r2.cloudflarestorage.com

# Confirm it's there:
aws s3 ls s3://perfectday-photos/ \
  --endpoint-url https://<account-id>.r2.cloudflarestorage.com

# Confirm public access is disabled (should return 403 or 404):
curl -I https://<account-id>.r2.cloudflarestorage.com/perfectday-photos/test.txt

# Clean up:
aws s3 rm s3://perfectday-photos/test.txt \
  --endpoint-url https://<account-id>.r2.cloudflarestorage.com
```

---

---

## Section 4 — Origin certificate (NUC deployment)

The Cloudflare→FortiGate hop uses a Cloudflare Origin CA certificate, which Full (strict)
accepts
([Cloudflare](https://developers.cloudflare.com/ssl/origin-configuration/ssl-modes/full-strict/)).
Browsers do not trust it; only Cloudflare's edge does.

- **Names:** `*.andrewlass.com, andrewlass.com`. A wildcard covers one level only
  ([Cloudflare](https://developers.cloudflare.com/ssl/origin-configuration/origin-ca/)), which is
  exactly our naming rule.
- **Made by:** a CSR generated on the FortiGate (the key never leaves it), signed under SSL/TLS →
  Origin Server → Create Certificate. Step-by-step:
  [`deploy/nuc.md` § Step 1](nuc.md#step-1--origin-certificate).
- **Expires 2027-11-16** (issued for one year). Cloudflare sends no expiry notice for Origin CA
  certificates. An expired certificate gives Cloudflare error 526 on every request.
- **At renewal**, tell the admin panel's Site card the new date (row 62), on the NUC:
  ```bash
  cd /opt/perfect-day
  sudo python3 scripts/nuc/lib/envfile.py set /etc/perfect-day/app.env ORIGIN_CERT_NOT_AFTER <YYYY-MM-DD>
  sudo docker compose --profile nuc up -d --no-deps --force-recreate admin
  ```
  The card warns under 60 days and shows a problem under 14.

---

## Public pages (`/p/`, `/v1/public/`): edge review before the wish-list deploy

Wish lists are the app's first link-only public pages: web `/p/{token}` and API `/v1/public/{token}`. Anyone with the link can open them, and guests who are not signed in can claim items. The API counts per IP and per route: 60 page loads a minute, 20 claims an hour and 20 un-claims (undos) an hour, however many items or lists those requests touch. Those counters live in the API process's memory, so an API restart resets them. Request bodies on the public POSTs are tiny JSON (`{"name": "..."}`, a few hundred bytes). The app sends `Cache-Control: no-store`, `X-Robots-Tag` and `Referrer-Policy: no-referrer` on these pages, and keeps the token out of Caddy's and the API's logs (`design/08-security-privacy.md` § Tokens in logs).

Work through this before the first deploy of the wish-list code. If it shows that strangers need stricter rules than family, the spec's fallback is its own hostname (Approach B, `docs/superpowers/specs/2026-11-23-invitations-and-wish-lists-design.md`).

Do not rely on any rule count or limit written down here. Read what the free plan offers in the dashboard on the day.

### Checklist (Cloudflare dashboard, zone `andrewlass.com`)

- [ ] **WAF managed rules.** Security > WAF. Note which managed rule sets are on for this zone and whether any of them is set to block or challenge a `POST` with a small JSON body to `perfectday-api.andrewlass.com/v1/public/...`.
  - Managed rules that are on today: ______________________
- [ ] **Existing custom and rate-limiting rules.** List every rule that matches `/p/` or `/v1/public/` (or all paths on the two hostnames).
  - Rules found: ______________________
- [ ] **What the free plan offers today.** Read, from the dashboard, how many custom rules and rate-limiting rules this zone may have and what limits they allow (period, counting key).
  - Offered on (date) ________: ______________________
- [ ] **Rate-limit rule on `/v1/public/`?** Decide whether to add one ahead of the API's own limits. It would survive an API restart, which the API's in-memory counters do not.
  - Decision and settings (path, rate, period, action): ______________________
- [ ] **Nothing caches `/p/*` or `/v1/public/*`.** Rules > Cache Rules, plus any page rules and "Cache Everything" settings. The app sends `no-store`; a cache rule that overrides it would serve one guest's page, with claim state, to another.
  - Cache rules found and what they match: ______________________
- [ ] **Cloudflare does not strip `X-Robots-Tag` or `Referrer-Policy`.** Check the transform rules, then confirm with the `curl -sI` check below.
  - Transform rules found: ______________________

### After the deploy

- [ ] On a phone on cellular (not the home Wi-Fi), open a `/p/` link and claim then un-claim an item.
- [ ] `ssh-nuc 'docker logs perfect-day-edge-1 2>&1 | grep "/p/" | tail -5'` shows `/p/[redacted]` and no token.
- [ ] **A refused request logs no token.** From a machine off the home network, load a public link 61 times in quick succession (a dead token is fine, e.g. `deadtoken123`), then read the API's log on the NUC:

  ```bash
  for i in $(seq 61); do curl -s -o /dev/null -w '%{http_code} ' 'https://perfectday-api.andrewlass.com/v1/public/deadtoken123'; done; echo
  # Expect: 60 x 404, then 429 at the end.
  ssh-nuc 'docker logs perfect-day-api-1 2>&1 | grep -c deadtoken123'
  # Expect: 0. Any other number means the token reached the API's log.
  ```

  - Result: ______________________
- [ ] **Invitations: make an RSVP and remove it.** From off the home network, on a published test invitation (not a real party), then clean up:

  ```bash
  curl -s -X POST -H 'Content-Type: application/json' \
    -d '{"name":"Test guest","answer":"yes","adults":1,"children":0,"food_note":"no nuts, peanut allergy"}' \
    'https://perfectday-api.andrewlass.com/v1/public/<token>/rsvps'
  # Expect: 201 with the guest's secret in the JSON.
  curl -s -o /dev/null -w '%{http_code}\n' -X DELETE -H 'X-Rsvp-Secret: <secret>' \
    'https://perfectday-api.andrewlass.com/v1/public/<token>/rsvp'
  # Expect: 204. Then open the invitation as its owner: "Test guest" must be gone.
  ```

  - Result: ______________________
- [ ] Response headers, from a machine off the home network (use a real link):

  ```bash
  curl -sI 'https://perfectday.andrewlass.com/p/<token>' | grep -i -E 'cache-control|x-robots-tag|referrer-policy|cf-cache-status'
  # Expect: Cache-Control: no-store; X-Robots-Tag with noindex; Referrer-Policy: no-referrer;
  # cf-cache-status BYPASS or DYNAMIC (not HIT)
  ```

### Added for invitations (RSVP)

Invitation pages use the same `/p/{token}` and `/v1/public/{token}/...` paths and the same methods (`GET`, `POST`, `DELETE`). Two request shapes are new. Same per-IP limits as above: 60 reads a minute, and 20 RSVP writes an hour per route (create, change, delete each counted on its own).

- [ ] **A POST with free text passes.** `POST /v1/public/<token>/rsvps` carries JSON: `{name, answer, adults, children, food_note, poll}`. With no poll it is about 1 KB. With poll answers a typical body is about 2 KB (3 short answers of up to 500 characters). The largest body the API accepts is about 94 KB (see the poll line below). The food note is free text, so check that no managed rule blocks a body like `{"food_note":"no nuts, peanut allergy"}`.
  - Result: ______________________
- [ ] **A custom request header passes.** `GET`, `POST` and `DELETE` on `/v1/public/<token>/rsvp` carry `X-Rsvp-Secret`. Confirm no rule strips or blocks it.
  - Result: ______________________

### Added for guest photos

Guests send photos from an invitation or an "Ask for photos" link. Same paths, new request shapes. Uploads are limited to 200 an hour per IP (and 200 an hour to make a sender), counted apart from the other writes.

- [ ] **A large POST reaches the API.** `POST /v1/public/<token>/photos` has the raw picture as its body, up to 50 MB (the page sends `Content-Type: application/octet-stream` and the `X-Photo-Secret` header). Cloudflare Free allows request bodies up to 100 MB, so 50 MB should pass. From off the home network, then clean up.

  The API checks the link and the secret **before** it reads the body, and reads the type only from the body. So the 415 below proves the body got through only when both of these hold; otherwise the answer comes before a byte of the body is read:
  - `<token>` is a live link that takes photos now: a test photo request turned on in the last 7 days, or a published, not cancelled test invitation whose party has started (else 404 `link_inactive` or 409 `photos_closed`);
  - `<secret>` is the one the first command returns, for that same link (else 404 `sender_not_found`).

  The body must also arrive within 5 minutes (else 408 `body_timeout`): about 1.4 Mbit/s for 49 MB.

  ```bash
  curl -s -X POST -H 'Content-Type: application/json' -d '{"name":"Test guest"}' \
    'https://perfectday-api.andrewlass.com/v1/public/<token>/photo-senders'
  # Expect: 201 with the sender's secret in the JSON.
  head -c 49000000 /dev/urandom > /tmp/big.bin   # not a picture: expect 415, which proves the body got through
  curl -s -o /dev/null -w '%{http_code}\n' -X POST -H 'X-Photo-Secret: <secret>' \
    -H 'Content-Type: application/octet-stream' \
    --data-binary @/tmp/big.bin 'https://perfectday-api.andrewlass.com/v1/public/<token>/photos'
  # Expect: 415. A 413 from Cloudflare (an HTML page) or a reset connection means the body was stopped on the way.
  # A 404 or 409 means a precondition above is not met: the body was never read, so it proves nothing.
  rm /tmp/big.bin
  ```

  - Result: ______________________
- [ ] **`X-Photo-Secret` passes** on `GET`, `POST` and `DELETE` of `/v1/public/<token>/photos...`. Confirm no rule strips or blocks it, and that it does not appear in Cloudflare's logs you can see (Security Events, Logpush if on).
  - Result: ______________________
- [ ] **RSVP bodies carry poll answers.** The RSVP `POST` body now has a `poll` list (up to 10 answers). No new paths or headers. A rule must allow a JSON body up to about 100 KB on `POST /v1/public/<token>/rsvps` (make an answer) and `POST /v1/public/<token>/rsvp` (change it) (largest the API accepts: about 94 KB; typical about 2 KB). After a deploy, send a full poll body to a dead link and expect 404 from the API, not a block; a saved answer gives 201. The home network is fine for this: the names resolve to Cloudflare there too.
  - Result: 2026-12-02, after the polls deploy, from the home network (the calls went through Cloudflare): bodies of 6,467 and 84,967 bytes on a dead link reached the API on both routes (404 from the API, no block). Andrew's QA is closed (2026-12-02), with signed-in poll saves (200) seen in the API log. A poll answer saved through a guest link (201) has not been seen there. The 94 KB maximum was not sent.

### Known items to weigh

1. Google's sign-in script loads only on the pages with the Google button (login and register), not on `/p/` pages. The root layout still makes the app's own sign-in refresh call there (to the API, not to a third party).
2. The per-IP limits live in API memory, so a restart resets them, and they are per process. The Cloudflare rule above is the only limit that survives a restart.
   - What I decided about each: ______________________

---

## Web Analytics stays off pages with a secret in the address (row 81)

Cloudflare Web Analytics adds a small script ("beacon") to pages to measure how fast they load. It must not run on a page whose address holds a secret. The Free plan allows 0 Web Analytics rules, so the exclusion is a Configuration Rule (Rules > Configuration Rules, zone `andrewlass.com`, phase `http_config_settings`). The zone has one other configuration rule (§ Email hiding).

- **Description:** Perfect Day: no Web Analytics on pages with a secret in the path (private links, emailed confirm/reset/restore links)
- **Expression:**

  ```
  (http.host eq "perfectday.andrewlass.com" and (starts_with(http.request.uri.path, "/p/") or starts_with(http.request.uri.path, "/s/") or starts_with(http.request.uri.path, "/invite/") or starts_with(http.request.uri.path, "/confirm/") or starts_with(http.request.uri.path, "/reset/") or starts_with(http.request.uri.path, "/restore/")))
  ```
- **Action:** `set_config` with `disable_rum: true`.

Check it (Cloudflare does not add the beacon for curl's default agent, so send a browser one):

```bash
UA="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
curl -s -A "$UA" -H "Accept: text/html" https://perfectday.andrewlass.com/p/x | grep -c data-cf-beacon
# Expect: 0
curl -s -A "$UA" -H "Accept: text/html" https://perfectday.andrewlass.com/login | grep -c data-cf-beacon
# Expect: 1
```

`/unsubscribe` stays measured: its secret is in the query string, and Web Analytics records no query strings.

The edge rule only works on a fresh page load. After sign-in the app reaches these pages by a full page load (`SECRET_PATH` in `apps/web/src/lib/nextPath.ts`), so the beacon already running on `/login` never reports them. A new page with a secret in its path must be added in three places: this rule's expression, `SECRET_PATH`, and `headers()` in `apps/web/next.config.js`. Privacy record: `design/08-security-privacy.md` § Performance data.

## Email hiding: off on the AI page only

Cloudflare's Email Address Obfuscation is on for the zone (Andrew, 2026-12-29: keep addresses from bots). It rewrites addresses in the HTML, and on `/ai` that made React report error 418 on every load (tracker row 154). A second rule in the same phase, `http_config_settings`, turns it off there:

- **When:** `(http.host eq "perfectday.andrewlass.com" and http.request.uri.path eq "/ai")`
- **Action:** `set_config` with `email_obfuscation: false`.

**Check:** `curl -s https://perfectday.andrewlass.com/ai | grep -c __cf_email__` prints 0, and the same for `/privacy` prints 1 or more. **Undo:** delete the rule.

## robots.txt and sitemap.xml

The web app serves `/robots.txt` and `/sitemap.xml` (`apps/web/src/app/robots.ts`, `sitemap.ts`; the page list is in `apps/web/src/lib/site.ts`). The zone has Cloudflare's managed robots.txt on (its "Content-Signal" block), and Cloudflare puts that block in front of the app's file. That is fine as long as the app's `Sitemap:` line still comes through. Check after a deploy:

```bash
curl -s https://perfectday.andrewlass.com/robots.txt | grep '^Sitemap:'
# Expect: Sitemap: https://perfectday.andrewlass.com/sitemap.xml
curl -s -o /dev/null -w '%{http_code} %{content_type}\n' https://perfectday.andrewlass.com/sitemap.xml
# Expect: 200 application/xml
```

The sitemap lists only the pages anyone can open without signing in. Diary content is never in it, so publishing or removing an entry does not change it.

## Markdown for agents (tracker row 102)

The web app answers `Accept: text/markdown` itself (`apps/web/src/proxy.ts`, `apps/web/src/lib/agentMarkdown.ts`). The home page, sign-in, sign-up and plans get a written markdown copy. Signed-in pages and link-only pages (`/p/`, `/s/`, `/invite/`) get a fixed note that holds nothing from the diary or the link. Browsers still get HTML.

- [ ] **Leave Cloudflare's own "Markdown for Agents" off** (Agent Readiness > Markdown for Agents, or the `content_converter` zone setting; Pro plan and up). When on, Cloudflare converts the origin's HTML instead of passing the request through. These pages render in the browser, so the converted copy would say "Loading…" in place of the app's own markdown.
- [ ] After a deploy, from off the home network:

  ```bash
  curl -s -D - -H 'Accept: text/markdown' 'https://perfectday.andrewlass.com/' | head -12
  # Expect: 200; content-type: text/markdown; charset=utf-8; vary with Accept; cache-control: no-store;
  # x-markdown-tokens; then "---" and "title: "Perfect Day"". A 403 or a challenge page means a bot
  # rule (Security > Bots) is stopping agents.
  curl -s -o /dev/null -w '%{content_type}\n' 'https://perfectday.andrewlass.com/'
  # Expect: text/html; charset=utf-8
  ```

  - Result: ______________________

## Setup sequence summary (NUC)

1. DNS: the three proxied A records in Section 1.
2. SSL/TLS mode: confirm Full (strict).
3. DDNS: token and zone ID into `10-secrets.sh`; confirm `proxied: true` (Section 2).
4. Origin certificate on the FortiGate (Section 4 and `deploy/nuc.md`).
5. FortiGate VIP, health check and proxy-mode policy (`deploy/nuc.md`).
6. Verify: `deploy/nuc.md` § Step 5.

The hybrid deployment adds R2 (Section 3).

---

## Cost summary

| Service | Plan | Monthly cost |
|---|---|---|
| Cloudflare DNS (full zone or API-only) | Free | $0 |
| Cloudflare DDNS (API calls from updater) | Free | $0 |
| R2 storage (first 10 GB free, $0.015/GB after) | Free tier | $0 at PoC scale |
| R2 egress | Always free | $0 |
| **Total** | | **$0** |

See [`deploy/hybrid.md`](hybrid.md) § Cost for the full hybrid cost breakdown
including CX21 (~€6/mo) and Backblaze B2 backup (~$0.01–0.05/mo).

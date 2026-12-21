# DNS and Email

## DNS topology

| Subdomain | Purpose |
|---|---|
| `perfectday.andrewlass.com` | Web app |
| `perfectday-api.andrewlass.com` | API |
| `perfectday-media.andrewlass.com` | Unused: photos go through the API (S-7); kept for a possible media host |

Every public name has exactly one label before `andrewlass.com`: Cloudflare's free Universal SSL covers only the apex and first-level subdomains (P-9). Current setup: [`deploy/cloudflare.md`](../deploy/cloudflare.md).
| `andrewlass.com` | Apex domain — controls email identity (SPF/DKIM/DMARC) |

## DNS records

### A/AAAA

All three names point to the NUC public IP (or cloud LB when deployed to cloud), proxied through Cloudflare.

| Name | Type | Value | Proxy | TTL |
|---|---|---|---|---|
| `perfectday.andrewlass.com` | A | `<NUC public IP>` | Proxied | Auto |
| `perfectday-api.andrewlass.com` | A | `<NUC public IP>` | Proxied | Auto |
| `perfectday-media.andrewlass.com` | A | `<NUC public IP>` | Proxied | Auto |

Proxied records always use TTL Auto (300 s); Cloudflare does not allow changing it (<https://developers.cloudflare.com/dns/proxy-status/>).

### TLS

Two separate TLS hops are used in the NUC deployment:

- **Browser ↔ Cloudflare:** Cloudflare Universal SSL (browser-trusted, auto-renewed by CF).
- **Cloudflare ↔ FortiGate:** Cloudflare Origin Certificate for `*.andrewlass.com, andrewlass.com`, signed by Cloudflare's private CA, **expires 2027-11-16** (Cloudflare sends no expiry notice). Installed on FortiGate; private key generated on FortiGate via CSR, never exported. See [`deploy/cloudflare.md` § Section 4](../deploy/cloudflare.md#section-4--origin-certificate-nuc-deployment).
- **Cloud:** provider-native cert manager or Cloudflare's automatic TLS.

Certificate expiry is a page-level alert in `design/observability.md`. Renewal failure must be caught before expiry, not after.

## Email deliverability (SPF, DKIM, DMARC)

Perfect Day's email is sent by Resend (row 127; Andrew chose it on 2026-12-20), never from the NUC. A residential IP can't deliver mail reliably: outbound port 25 is usually blocked, and such addresses are on blocklists. Resend hands the mail to Amazon SES, and is moving domains onto its own sending engine, Resend Forge (<https://resend.com/docs/resend-forge.md>).

The sending domain is `perfectday.andrewlass.com`, the name people know. Resend's records sit under it, at `send.` and `resend._domainkey.`, so they don't clash with the site's own proxied record. All are **DNS only** in Cloudflare (<https://resend.com/docs/add-a-domain.md>). Andrew added them by hand on 2026-12-20; they were checked against Resend's values the same day and again on 2026-12-21 at 1.1.1.1:

| Name | Type | Value | What it does |
|---|---|---|---|
| `send.perfectday.andrewlass.com` | MX | `10 feedback-smtp.us-east-1.amazonses.com` | Bounces come back here (the envelope sender) |
| `send.perfectday.andrewlass.com` | TXT | `v=spf1 include:amazonses.com ~all` | SPF for the envelope sender |
| `resend._domainkey.perfectday.andrewlass.com` | TXT | `p=MIGfMA0…` (Resend's public key) | DKIM, selector `resend` |
| `rsend.perfectday.andrewlass.com` | CNAME | `send.forge.rmta.net` | Resend Forge's bounce address, used once the domain moves there (no way back after) |
| `_dmarc.andrewlass.com` | TXT | `v=DMARC1; p=reject;` | DMARC for the whole domain |

**DMARC is `reject` for all of `andrewlass.com`** (Andrew changed it from `p=none` on 2026-12-20). Subdomains inherit it. Perfect Day's mail passes because the DKIM signature is for `perfectday.andrewlass.com` and SPF passes for `send.perfectday.andrewlass.com`; both align with the From address under relaxed alignment. Checked on a real confirm email on 2026-12-21, in Gmail's headers: `dkim=pass` (`@perfectday.andrewlass.com`, `s=resend`), `spf=pass`, `dmarc=pass (p=REJECT)`. Anything else that ever sends as `andrewlass.com` or one of its subdomains (a mailbox, a NAS or router alert) must be signed first or it will be refused. The record has no `rua`, so no aggregate reports arrive.

No PTR record is needed: Resend and Amazon SES send from their own addresses.

## Outbound mail provider

**Resend, free plan:** 3,000 emails a month and 100 a day (<https://resend.com/pricing.md>). The app holds round-ups once 90 have gone in a day (`07-notifications.md` § Email). Resend keeps every email's address and content for 30 days, in the US, with no setting to turn that off (<https://resend.com/security/gdpr.md>), so the emails carry a link and counts only. Open and click tracking are off.

The provider sits behind one small interface, `apps/api/app/services/email/sender.py` (plain `httpx`, no SDK), so moving to Cloudflare Email Service or Amazon SES later is a small change. Andrew, 2026-12-20: "We will absolutely move to cloudflare or ses when it matters."

**The key** is a sending-only key for this domain, made by Andrew in Resend ("PD NUC"). It is `RESEND_API_KEY` in the NUC's `app.env`, set only through the hidden prompt of `sudo ./scripts/nuc/15-update-config.sh --resend-key` ([`secrets.md`](secrets.md); runbook [`deploy/nuc-ops.md`](../deploy/nuc-ops.md) § B-Email). Without a key (dev, CI, the browser tests) the app uses a log sender, and the dev mailbox shows what would have gone.

SendGrid was the earlier plan; the app never sent through it, its free plan ended in 2025 (<https://www.twilio.com/en-us/changelog/sendgrid-free-plan>), and its key was revoked on 2026-12-21.

## Inbound mail

Perfect Day receives no mail. Resend's receiving was skipped (Andrew, 2026-12-20): the Google Workspace mailbox `pd@bdsys.net` already covers it.

| Address | Routes to |
|---|---|
| `no-reply@perfectday.andrewlass.com` | Nothing: it only sends |
| `pd@bdsys.net` | Andrew's Google Workspace mailbox. Answers to messages to the developers go from here, outside Perfect Day. |

## Sender identity

| Field | Value |
|---|---|
| From | `Perfect Day <no-reply@perfectday.andrewlass.com>` (`EMAIL_FROM`; Resend refuses an address outside `perfectday.andrewlass.com`) |
| Reply-To | None |
| Sending domain | `perfectday.andrewlass.com`, verified in Resend, region us-east-1 |

## Email templates

Templates are code, not the provider's: `apps/api/app/services/email/templates.py` renders each email's subject, plain text and a small HTML body with inline styles and no outside images. What is sent today: `07-notifications.md` § Email (confirm your email, password reset, weekly round-up).

Planned, not built:

| Template | Trigger | Content |
|---|---|---|
| Magic link | `POST /v1/auth/magic-link/request` | One-time sign-in link (15-min TTL) |
| Account deletion grace | Account marked for deletion | "Your account will be deleted in 7 days" + restore link |
| Account deletion restore window closing | Day 6 of 7-day grace | "Last chance to restore" |
| Diary deletion grace | Diary marked for deletion | "Your diary will be deleted in 30 days" + restore link |
| Diary deletion restore window closing | Day 28 of 30-day grace | "Last chance to restore" |
| Shared diary invite | `POST /v1/diaries/{id}/invitations` | Invite link |
| Admin impersonation notice | `POST /v1/admin/users/{id}/impersonate` | "An admin viewed your account" with timestamp (see M20) |
| Email address changed | `PATCH /v1/auth/me` (email change) | Sent to old address with revert link (see M21) |

## Deliverability monitoring

- **Now:** the admin panel's Email card (sends, failures, mail waiting) and Resend's dashboard on Andrew's account. A failed send shows under Needs attention.
- **Post-launch:** alert in `design/observability.md` on bounce rate > 5% and on spam complaint rate > 0.1%.
- **DMARC reports:** none: the record has no `rua`. Add one before sending anything else as `andrewlass.com`.

## Dynamic DNS (Comcast residential IP)

The NUC sits behind a Comcast residential connection with a dynamic public
IPv4. Comcast does not guarantee a static lease — the address can change
on modem reboot, lease renewal, or upstream maintenance. The DNS A records
above (`perfectday.andrewlass.com`, `perfectday-media.andrewlass.com`)
must track the current WAN IP automatically, otherwise the service goes
dark whenever the lease rolls.

### Recommended approach: Cloudflare DDNS via API

Use Cloudflare as the authoritative DNS for `andrewlass.com` (already the plan
per the TLS section above) and run a small updater on the NUC that pushes
the current WAN IP to Cloudflare's DNS API on a schedule.

**Why Cloudflare over a dedicated DDNS service:**
- DNS is already at Cloudflare, so no second vendor to operate.
- We get to keep the real domain (`perfectday.andrewlass.com`) instead of
  a third-party hostname like `perfectday.duckdns.org`.
- Free plan covers unlimited A-record updates.
- API token can be scoped to "Edit DNS for zone andrewlass.com" only — much
  smaller blast radius than a global API key.
- No periodic confirmation emails / hostname-expiry games.

**Mechanism:**
1. Create a Cloudflare API token scoped to `Zone.DNS:Edit` for `andrewlass.com`.
   Store on the NUC at `/etc/perfect-day/cloudflare-ddns.config.json`, mode 0600.
2. Run [`ddclient`](https://ddclient.net/) (Perl, in Debian/Ubuntu repos)
   or [`cloudflare-ddns`](https://github.com/timothymiller/cloudflare-ddns)
   (Python, Docker-friendly) as a systemd service or container on the NUC.
3. Updater polls a "what's my IP" endpoint (e.g., `https://api.ipify.org`)
   every 5 minutes, compares against the current Cloudflare record, and
   `PATCH`es the A record only on change.
4. TTL stays at 300s (already the documented PoC value), so propagation
   after a Comcast IP roll is bounded by ~5 min poll + 5 min TTL = ~10 min
   worst case.

**Reference (Cloudflare official):** [Managing dynamic IP addresses](https://developers.cloudflare.com/dns/manage-dns-records/how-to/managing-dynamic-ip-addresses/)

### Alternatives considered

| Service | Verdict |
|---|---|
| **DuckDNS** ([duckdns.org](https://www.duckdns.org/)) | Free, AWS-hosted, simple token-based update URL. Good fallback, but only gives a `*.duckdns.org` hostname — would force a CNAME hop and a second cert SAN. Use only if Cloudflare DDNS goes down. |
| **No-IP free** ([noip.com/free](https://www.noip.com/free)) | Free tier requires manual confirmation **every 30 days** by clicking an email link, or the hostname expires. Operationally hostile for a passive home server. Skip. |
| **Dynu, FreeDNS afraid.org** | Workable but adds a vendor for no win over Cloudflare. Skip. |
| **FortiGate built-in DDNS** | The FortiGate edge supports DDNS to several providers natively, including Cloudflare via custom API endpoints. Worth using if available — removes the need for a script on the NUC. Verify exact provider list against the deployed FortiOS 7.2+ config; if Cloudflare is supported, prefer this and drop `ddclient`. |

### Failure mode and alert

If the WAN IP changes and the updater fails to push within 15 minutes,
DNS resolves to a stale address and the site is down. Add a synthetic
check (covered in `design/observability.md`) that resolves
`perfectday.andrewlass.com` and compares to the current public IP
(`api.ipify.org`); page on mismatch lasting > 15 min.

### Verification

> **Note:** With Cloudflare proxy **on** (orange cloud), `dig +short perfectday.andrewlass.com`
> returns Cloudflare anycast IPs, not your home WAN IP. This is expected. To verify the DDNS
> updater pushed the correct origin IP, check the A record value directly in the Cloudflare dashboard,
> or compare `docker compose logs cloudflare-ddns` output against `curl https://api.ipify.org`.

1. Note the current A record origin IP in the Cloudflare dashboard (DNS tab) for `perfectday`.
2. Reboot the Comcast modem (forces a DHCP renew; the lease often, but
   not always, returns a different IP).
3. Within 10 minutes, the Cloudflare dashboard A record should match `curl https://api.ipify.org`
   from the NUC. `dig +short perfectday.andrewlass.com` will return CF anycast IPs — that is correct.
4. `curl -s https://perfectday-api.andrewlass.com/readyz` returns 200 from
   off-network (mobile hotspot).

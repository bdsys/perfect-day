# Phone notices: "A new entry from Dad"

Status: **the feature approved by Andrew 2026-12-22**, knowing that Apple, Google or Mozilla relays the notice, that `/ai` says so first, and that it has an off switch. The design below was written during the autonomous run; he has not read it.

"Andrew" marks what he decided. "Lead" marks a choice by the coordinating Claude session. "Call" marks what this design filled in. Andrew can change any of them.

## Why

`design/00-vision.md`: "An entry nobody sees has only done half its job." Today family learn about an entry by opening the app, or from Sunday's round-up. A phone notice tells them the same hour, and the parent does nothing for it.

## Goals

1. **Family get a notice when a diary they follow has a new entry** (Andrew): "A new entry from Dad". Several at once: "New entries from Dad" (call). Someone without a display name: "A new entry on Perfect Day" (call).
2. **Off until the person turns it on** (Lead). Two places, never a permission prompt on page load:
   - one invitation on the Feed, "Get a notice on this phone when there's a new entry", with Turn on and Not now. Not now is for good on that browser;
   - a switch in Profile → Notices, "New entries, on this phone".
3. **iPhone and iPad:** web push works only for a site added to the Home Screen (iOS 16.4 on). In the browser both places show the steps instead of a button (Lead). The Home Screen app then has its own invitation.
4. **At most one notice per diary per sitting** (Lead). A notice waits until nothing was published in that diary for 10 minutes, or 30 minutes after the first entry. Then no other from that diary for 3 hours; what comes in between is told after it, unless seen by then (calls). Diaries of the same keeper that are due together share one notice (call).
5. **Quiet at night** (Lead): 20:00 to 07:00 in the person's time zone, the default already in `notification_preferences` and `design/07-notifications.md`. A notice that would fall in it goes in the morning. Zone: the browser's saved one, else their first diary's, else Los Angeles, as for the round-up.
6. **Only what is still news.** The Feed's own rule (`app/services/feed.py`): published, not deleted, in a diary the person can open right now, not published or written by them, not seen since. So opening the Feed cancels a waiting notice, and removal from a diary does too. Also only entries published in the last 24 hours, and after this phone was turned on (calls).
7. **Tapping opens the Feed** (Lead).

## How it fits what is already there

- **The bell.** The bell's rules about who may see what stand: drafts are only for people who may edit a diary (`sharing.may_edit_diary`), and phone notices never mention drafts. A published entry is for every member, viewer or editor, by the Feed's rule, and so is this notice.
- **The other switches.** "Diary notifications" is about drafts, "Weekly round-up" about email. This one is separate and per device, because the browser's permission is too. A diary the person has muted sends none.
- **Photos added later (PR #248).** The Feed may show "4 new photos" on an entry already seen. That is no phone notice: only a new entry is, as for the round-up (call; asked of Andrew).

## Non-goals

- Notices about drafts, comments or reactions; choosing hours, or a switch per diary.
- The phone app's Expo push (`design/07-notifications.md`).
- Working offline. The service worker shows notices and nothing else.
- Microsoft's push service (Edge on Windows): Andrew approved Apple, Google and Mozilla. Such a browser is told it can't get notices.

## Anti-goals

- A company in the middle learning anything about the child.
- Private pages or photos kept on the phone by a service worker.
- A parent who gets asked "did you turn it off?". Signing out, losing access or a dead phone clean up by themselves.
- A buzz per entry when a parent publishes a week in one go, or at 3 in the morning.

## Constraints

- **The payload** is one line, encrypted for that browser (RFC 8291) and padded to a fixed length, so its size doesn't give the name away. It holds the keeper's display name as the Feed shows it, never an email address, and no id, link, child's or diary's name, title, text or photo. The relay still sees which browser, when, and that Perfect Day sent it.
- **A keeper's display name is theirs to choose**, so it could itself name a child ("Emma's Dad"). It is what the family already sees, encrypted.
- **The key.** One P-256 key pair identifies us to the relays (RFC 8292). The private half is `VAPID_PRIVATE_KEY` in `app.env`: 64 hex characters, made on the server by `40-update.sh` with `envfile.py ensure … hex32`; the public half is worked out from it. Missing or unusable: the feature is hidden everywhere. Losing it means every phone must be turned on again, which the app does by itself on the next visit.
- **Subscriptions are personal data** (`push_subscriptions`): the relay's address for one browser and its two public encryption values. They go with the account.
- **A phone belongs to a sign-in.** A subscription records the session it was made in (the refresh token's family). When no live token of that session is left, nothing is sent and the row is deleted. That one rule covers Sign out, Log out on all devices, a password reset, a Google claim, a stolen-session alarm and deleting the account, without each of them having to remember it. A session that only ran out after 30 days without a visit still gets notices: that person is the one to call back (call).
- **SSRF.** The browser supplies the address we post to. Only `https`, the default port, no user name, and these hosts: `fcm.googleapis.com`, `jmt17.google.com` (Chrome's newer one), `updates.push.services.mozilla.com`, `*.push.apple.com` ([Apple](https://developer.apple.com/documentation/usernotifications/sending-web-push-notifications-in-web-apps-and-browsers), [list of push hosts](https://github.com/pushpad/known-push-services)). Checked when saved and again before each send; redirects are not followed.
- **Logs and telemetry** never hold an address: it travels in request bodies, and a failure is logged as the relay's name and the status code.
- **Limits:** 10 devices per person (the oldest goes), 20 sign-ups an hour.
- The server has 8 GB, shared: no new process.

## Approaches

**What decides a notice (call).**
- **A task every 2 minutes works it out from the entries: chosen.** Two times on `diary_permissions` remember what was told. Nothing to cancel when an entry is unpublished, deleted, seen, or a person removed, and the publish button does no extra work. Costs up to 2 minutes.
- Queue a message when an entry is published. Sooner, but every undo has to find and drop it, and a sitting has to be pieced together from separate messages.

**Library (call).** Checked on 2026-12-22, on PyPI and GitHub.

| | Licence | Latest | Brings |
|---|---|---|---|
| **`http-ece` + PyJWT: chosen** | MIT | 1.2.3, 2026-12-17 | nothing new: `cryptography` and PyJWT are here already |
| `webpush` | MIT | 1.0.6, 2025-10-29 | nothing new; one maintainer |
| `pywebpush` | MPL-2.0 | 2.5.0, 2026-08-30 | `aiohttp`, `requests`, `py-vapid` (MPL-2.0) |

`http-ece` is kept by the web-push-libs group and written by the author of RFC 8188, on which RFC 8291 rests. It is one 430-line file and does the encryption; the signed header is an ordinary ES256 token, which PyJWT makes. A test decrypts the RFC's own example. The request goes through `httpx`, as elsewhere.

**Sent once or at least once (call).** The task notes the notice as told before sending, so a crash can lose one but never repeat one. If every phone of a person fails for a passing reason (a timeout, 429, 5xx), the note is undone and it is tried again after 15 minutes, for as long as the entry is under 24 hours old. 404 and 410 delete the subscription.

## Weighed against the core goal

- **Family sees it:** the point of it.
- **Less parent effort:** nothing to do or set.
- **Private:** the cost. A relay learns that a browser hears from Perfect Day, and when. It can't read the notice. Hence off by default, and Andrew's approval.
- **True:** says only that an entry exists and who keeps the diary.

## Promise to families

**Touches it:** a third party relays something new. `/ai` gets "Who delivers phone notices?" and a line under "Who else gets anything?", in its own PR (`feat/phone-notices-announce`) that is **deployed first**. The off switch is the feature being off until turned on, Profile → Notices, and signing out. `/privacy` says what is kept (the browser's push address) and who receives it, in the same PR. The dates on both pages, `AI_TERMS_VERSION` and `PRIVACY_VERSION`, are set by the lead on the day it ships.

## Verify

- The RFC 8291 example decrypts and re-encrypts; the signed header verifies with the public key.
- Publish three entries: one notice, 10 minutes after the last. Publish at 22:00 the reader's time: it comes at 07:00.
- Nobody hears of a draft, their own entry, an entry already seen, or a diary they were removed from between publishing and sending.
- Sign out, a password reset, deleting the account, a 410, or the last shared diary going: the row is gone.
- `http://`, an IP address, another port, `fcm.googleapis.com.evil.example`: refused, and never requested.
- No key: `/v1/auth/me/push` says unavailable, and neither the Feed nor Profile shows anything.
- `sw.js` has no `fetch` handler and never touches `caches`.
- On the server: `VAPID_PRIVATE_KEY` is in `app.env` once, unchanged by a second deploy.

## Docs to change once it works in production

`design/02-data-model.md`, `design/03-api-surface.md`, `design/07-notifications.md`, `design/08-security-privacy.md`, `design/THREATMODEL.md`, `design/secrets.md` (`VAPID_PRIVATE_KEY`), `COMPETITION.md` (P: notifications), the tracker.

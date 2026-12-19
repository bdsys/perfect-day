# The Mailbox shows who is writing, and messages can be deleted (tracker row 123)

Status: approved by Andrew 2026-12-19 ("Don't put the disclaimer in the /ai page." Otherwise "it's good to go"). Approach 1 picked by him the same day. Built, deployed and confirmed by Andrew 2026-12-19 (PR #216). Builds on row 111 (`2026-12-15-developer-mailbox-design.md`). Size: a small change.

## Intent

Andrew, 2026-12-18: "I want the contact to contain the username and email of the sender as well as meta data about their account (last login IP and country if that's accessible and also number of diaries and entries as well as number of diaries they share and have shared with them)". Why (2026-12-19): "help me troubleshoot their issue without having to ask for details". Scale: "I don't think this will be a support avenue mostly". Added the same day: "can you also add a feature to delete messages from the admin mailbox?"

## Goals

- A message shows enough about the sender's account to start troubleshooting without writing back for details.
- Andrew can delete a message.

## Non-goals

- A separate account page, support tickets, or searching the logs by account.
- Recording IPs at sign-in, or for anything except a message.

## Anti-goals

- Families' details reaching a third party, the AI, another user or the logs.
- Keeping a second copy of account details that goes out of date.

## Approaches

1. **Save only what can't be looked up later; look up the rest when the Mailbox opens. Picked.** Always current, and stores little. Costs: a problem that fixed itself before the message was read may not show.
2. Save everything at Send. Shows the moment exactly, but goes out of date and copies account details into every message.
3. A new account page linked from the message. Useful without a message too, but more work and one more click.

## Design

**Saved at Send** (new nullable columns on `developer_messages`, one migration):

- **IP:** the visitor's address as the API already sees it (row 71).
- **Country:** Cloudflare's `CF-IPCountry`, kept only if it is two letters or digits. Already arriving: on 2026-12-19 all 1,527 production requests of the last 24 hours that came through Cloudflare carried it. No lookup service.
- **Browser:** the `User-Agent`, first 300 characters.

Andrew asked for the last sign-in's IP. This saves the IP at Send instead: people stay signed in for weeks, and the IP's use is finding the sender's requests in the server logs. Proposed 2026-12-19; he picked approach 1 without objecting.

**Looked up when the Mailbox opens:**

- name (`display_name`, or "no name"), account email, plan, date joined;
- Google Calendar: connected, disconnected (since when: Google or the family ended the permission) or not connected (`calendar_state`: never connected, disconnected in Perfect Day, which deletes the connection, or connected without calendar access);
- diaries owned; entries in them, published and drafts apart; own diaries shared with at least one person; diaries shared with them. Deleted diaries and entries are left out;
- for each diary they own: its name, when it last scanned, the result, and the scan's error message as the family sees it.

```
Sam Example · sam@example.com · Plus · joined 2026-11-02
Sent 2026-12-19 14:05 UTC · Safari on iPhone · US · 203.0.113.7
"My calendar events stopped showing up"
Reply to: sam@example.com

Google Calendar: DISCONNECTED since 2026-12-17
Diaries: 2 · Entries: 41 published, 3 drafts
Shares 1 diary · 2 diaries shared with them
  Sam's diary    last scan 2026-12-19 13:10   failed: (the message)
  Trips          last scan 2026-12-19 13:12   ok
[Done]  [Delete]
```

Account facts are headed "Account now", so they aren't taken for how things were at Send. They show on open messages; a done message shows the first two lines only *(my call)*. Messages from before this change say "not recorded" for IP, country and browser.

**IP retention:** a nightly job clears the IP from messages older than `LOG_RETENTION_DAYS` (90), the same setting as the logs it is matched against. Country and browser stay with the message. As with deleted messages, a cleared IP stays in the encrypted backups for up to about 3 more months.

**Finding the sender's requests** (added by Andrew during the build, 2026-12-19: "you need that command for ip lookup to be a gui tool option in the admin web portal"; "or it can be in the log page. either way"):

- A "Requests by IP" page in the admin panel, `/logs/requests`, opened from a message's IP or from the Logs page. From a message it shows that address's requests in the hour before it was sent; or type an address, how far back (1 hour to 7 days) and up to when.
- It reads the edge's request lines already in the logs database: time, status, method, path and site, newest first, at most 500. No headers, and nothing after a path's `?`.
- The address is never in the page's own web address, which would put it in the logs again: the link carries the message's id, and the form posts.
- It says that people in one home or on one mobile network can share an address.

**Deleting a message** *(details are my calls)*:

- A Delete button on open and done messages opens a page that shows the message and asks to confirm. No typing and no password again, unlike deleting a diary: a message is not a family's diary.
- It is deleted for good, with its IP, country, browser and callback email. There is no undo. Copies stay in the encrypted backups until those age out, about 3 months (30 nightly and 3 monthly are kept, `scripts/nuc/lib/backup.sh`).
- The audit log records that a message was deleted and its id, never its text or sender. Deleting an already deleted message just returns to the Mailbox.
- The sender isn't told. A deleted message no longer counts toward the 3-a-day limit.

## Promise to families: touched

Nothing goes to a third party, and nothing here goes to the AI. An IP, country and browser kept with a message is still a change to how families' data is handled, so families are told where it happens:

- **On the contact form, with the feature:** "We'll see your account details, browser, country and IP address with this message, to help us fix problems."
- **Not on `/ai`** (Andrew, 2026-12-19). That page publicly promises to announce changes to what the AI is sent and to who receives it; this is neither. `design/08-security-privacy.md` § Our promise to families says every handling change goes on the page, so the build records this decision there.
- `design/08-security-privacy.md` § Messages to the developers is updated with the build, including the 90 days and the backups.

All of it goes with the account when the account is deleted, as messages do today.

**Core goal:** a parent with a problem gets help with less back and forth. It costs them a little privacy, which is why they are told.

## Verify

- From a phone, send a message: the Mailbox shows the right name, plan, browser and country, and the IP matches the phone's (try Wi-Fi and mobile data).
- The counts match SQL for an account with diaries, drafts, published entries and shares both ways, with a deleted diary and entry left out.
- An account with Google disconnected and a failed scan shows both; one with no calendar connection says "not connected".
- No name, no diaries, and a message from before the change all read clearly.
- Opening the Mailbox doesn't run more queries per message as messages grow.
- Pressing a message's IP lists that address's requests before it was sent, and nobody else's; a typed address works too, and a wrong one is refused.
- Delete removes the row, after a confirm, from either list; the home count drops; without the form's CSRF token it is refused; the audit entry holds no text or email.
- The nightly job clears a 91-day-old IP and leaves an 89-day-old one.
- The API's own log line still holds only the message's id and length.
- `make test-all`, then the dev-stack check, before merge.

## Left to the builder

Column names, the migration number, how the browser's short name is worked out (the full `User-Agent` stays available on the page), page layout and styles in light and dark.

# Choose which Google calendars a diary reads (tracker rows 56 and 76)

Status: **built 2026-12-22, not yet seen by Andrew.** Andrew asked for row 76 on 2026-12-02 ("Choose which Google calendars a diary reads"); it is the tracker's words, not a design he approved.

"Andrew" marks what he decided in a repo document. "Call" marks what Claude chose and Andrew can change.

## Why

A diary reads only its owner's main Google calendar. A family calendar shared by both parents, or a school's, is never seen, so what happens there never becomes an entry. For many families that is where the children's things are.

The vision's four tests (`design/00-vision.md`):

- **Less work for the parent: serves.** Happenings in the family calendar become drafts by themselves. Costs one screen, visited once, and only by a parent who wants it.
- **The family sees the entries: serves.** More of what happened gets written up.
- **Private to the people invited: neutral, with care.** The app reads nothing the owner didn't tick, and only the owner sees the names of their calendars.
- **True to the source: serves.** Entries are still written only from calendar events. A hidden ("private") event in someone else's calendar has no title and never speaks for one that has.

**Promise to families** (`design/08-security-privacy.md`): touched lightly. No new company, and no new kind of data: the AI is sent what it is sent today about an event that becomes an entry. But the events can now come from more calendars, some of them shared by other people, when the owner ticks them. The `/ai` page's Google line says so from the same release, and its date moves. Not ticking a calendar is the way to turn it off.

## Goals

1. **Diary settings has a "Calendars" card.** It lists the owner's Google calendars with a checkbox each, main calendar first, then their own, then ones shared with them, marked "Shared with you". One button, "Save calendars" (call: a button and not a save per tick, because ticking one makes the app read it).
2. **Nothing changes until the owner saves a choice.** Every existing diary, and every new one, reads the main calendar only (call for new diaries: the same start for everybody).
3. **Only ticked calendars are read, ever.** Not a newly created one, not one somebody shares later. Unticking the last one is refused ("Choose at least one calendar"): Auto-scan, just above, is the switch for reading none.
4. **Turning one off** stops new entries from it and keeps every entry already made. Its events that made no entry are deleted (Andrew, 2026-12-24). They are read again if it is turned on again.
5. **A calendar ticked later starts gently.** Its past events follow the name rule's cap (Andrew, row 79): at most 5 drafts, 3 on Free, the newest. So do the rules the owner wrote, each for each calendar ticked (Andrew, 2026-12-24). Events after that become drafts as usual. The rest are in the event picker.
6. **One calendar failing doesn't stop the others.** What could be read is read, and the scan says that one couldn't.
7. **A calendar that is gone** (deleted, or no longer shared) says so on its row, and in the scan's result, until the owner unticks it.
8. **Hand-over clears the choice** (already so). The new owner starts from their own main calendar, with scanning off.

## Non-goals

- A co-parent's own Google account feeding the diary.
- Choosing on the new-diary page, or telling the parent to look at other calendars. The default is right for a parent who never opens settings.
- Different rules for different calendars.
- Calendars that aren't in Google.

## Anti-goals

- Reading a work calendar, or somebody else's, that the parent didn't choose.
- A flood of drafts after ticking a box.
- The same meeting in two calendars making two entries, or being rewritten over and over.
- A calendar's name or address in a log. Its id is often an email address.

## Constraints

- **No new permission.** `calendarList.list` accepts `calendar.readonly`, which every connected owner has given: <https://developers.google.com/workspace/calendar/api/v3/reference/calendarList/list>. Nobody reconnects.
- The server checks every id against the owner's own Google list. The page can't add a calendar the account doesn't have.
- Calendars where Google shows only free/busy are not listed (`minAccessRole=reader`): their events have no titles.
- At most 10 calendars a diary (call): each is at least one request to Google at every scan.
- Google answers "slow down" with 429 or 403 (<https://developers.google.com/workspace/calendar/api/guides/errors>); both wait and try again.

## Row 56: one token and one copy per calendar

**Tokens.** Google's sync token belongs to one calendar. The main calendar's stays in `scan_jobs.last_calendar_cursor`, so the upgrade reads nothing again and the release before still works after a rollback. Any other calendar's is on its `diary_calendar_filters` row. Tokens are saved once everything read is stored. A token Google refuses (410 expired, 400 not valid here, as after connecting another account) starts that calendar again.

**Copies.** The same meeting has the same Google id in every calendar it is in, and the copies can differ: an invitation can hide the guest list.

- **Each calendar's copy is its own row: chosen (call).** `events.calendar_id` joins the key. A copy is compared only with what its own calendar said before, so two different copies never look like an edit and never queue a redraft. Row 101's twins already make copies of one happening a single entry, a single line in the picker and a single event in the prompt.
- One row, and the first calendar wins. Smaller, but a cancellation in one calendar would delete the event the other still has, and something must remember which calendars have it.
- One row, and the fullest copy wins. The same problem, and each scan has to compare against a copy it no longer has.

**Which copy wins:** the one that says the most, as row 101 decided: a title first (new: a hidden event has none), then a place, more guests, longer notes. It is decided when the entry is written or shown, so it doesn't depend on which calendar was read last.

**Moving an event between calendars** arrives as a cancellation in one and a new event in the other. Cancellations are applied after every calendar's events are stored, and the other copy takes over the entry first.

## Row 76: how it works

**Stored** (migration 0050), on `diary_calendar_filters`, one row per calendar the owner ever chose for the diary:

| Column | Meaning |
|---|---|
| `enabled` | ticked |
| `name` | Google's name for it, to show it when Google no longer lists it. NULL for the main one, whose name is the owner's email address |
| `sync_token` | above |
| `last_read_at` | when it was last read to the end |
| `choose_past` | its past events are waiting for the rules' choice |
| `past_until` | an event over by then makes a draft only from a rule it was chosen for |
| `problem` | `gone` or `failed` at the last read |

No rows: the main calendar only. The names of calendars that were never ticked are not stored. Rows go with the diary, the account and a hand-over.

**A turned-off calendar** keeps its row, so that a slip of the thumb is recognised. Its events that are on no entry are deleted, and its sync token: Google would only tell what changed since. A scan may be storing its events at that moment: it stores nothing more of a calendar that is off, saves no token for one whose row changed since the scan began, and deletes what was left. The whole read when it is ticked again asks for deleted events too, so one cancelled while the calendar was off is handled as any cancellation.

**The cap for a calendar ticked later.** The name rule may make drafts from at most 5 (3 on Free) past events of the last 30 days *in total*, counting those it chose before (call). A diary that got its 5 yesterday gets none from the family calendar's past; one whose main calendar had nothing gets all 5. On Free this keeps the month's 5 AI drafts from going to one afternoon of setup, the reason Andrew gave for 3. A rule the owner wrote gets the same number for each calendar ticked, from the 90 days a scan reads, counting what it chose from that calendar before. On a calendar that was read all along it has no cap (Andrew, row 79).

A calendar turned on again is treated like a new one, unless it was read in the last day. That is a slip of the thumb: what it had passed over stays passed over, and what ends after its last read is drafted as usual.

**When one of several fails during a first choice** (the note in row 76): the choice waits for up to two more scans, which come after 2 and 4 minutes. Then it is made from the calendars that could be read, and the late one gets its turn when it works, inside the same total.

**Errors.** Not found (404) and refused (403, not a rate limit) mean `gone`: shown, not retried sooner. Anything else is `failed` and uses the usual backoff. If the token itself is refused (401), or no calendar could be read, the scan fails as it does today. A backfill reads what it can and says when one calendar couldn't be read.

**Access.** `GET` and `PUT /v1/diaries/{id}/calendars` are for the owner only. An editor gets 403, a stranger 404. The scan's messages, which people in the diary can read, never name a calendar.

## Verify

- Two calendars scanned twice give each event once: one entry, one line in the picker, one draft queued.
- Turning one off stops new entries, keeps old ones with their events (in the trash too) and deletes its other events; on again, it is read whole.
- A weekly event in a calendar ticked later: a rule the owner wrote makes the newest 5 (3 on Free); "Apply to past days" makes the rest.
- Hand-over clears the choice, and a scan by the new owner reads only their main calendar.
- A diary nobody changed sends Google the same requests as before.
- 30 matching events in a calendar ticked later give at most 5 drafts (3 on Free), the newest, and a second scan adds none.
- One calendar failing: the other's events are stored, its token kept, the scan says so. Gone: the same, without retrying sooner.
- The migration goes up and down on a database with copies.
- `apps/web/e2e/choose-calendars.spec.ts` at 360 px, light and dark.

## Decided by Andrew, 2026-12-24

1. **Unticking a calendar deletes its events that never became part of an entry.** Any entry keeps its events, drafts and those in the trash too. The card says so before saving. Ticked again, the calendar is read anew.
2. **A rule you wrote makes at most 5 drafts (3 on Free) from the past of a calendar you tick.** "Apply to past days" on the rule still makes them all.

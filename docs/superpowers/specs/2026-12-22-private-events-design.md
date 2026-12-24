# Events marked private in Google

Status: **built 2026-12-23.** Andrew decided the rule on 2026-12-22: private events make no automatic drafts, "but allow for manual import on private", and events the parent declined keep making drafts, because the other parent may have gone. Everything marked "call" is Claude's and Andrew can change it.

## Why

A parent who marks an event private in Google has said that it isn't for everybody. Until now Perfect Day didn't look: the event became a draft like any other, and its title, place and notes went to the AI.

The vision's four tests (`design/00-vision.md`):

- **Private to the people invited: serves.** The mark means what the parent expects.
- **Less work for the parent: a small cost.** A child's event that somebody marked private has to be picked by hand.
- **The family sees the entries, true to the source:** neutral.

**Promise to families** (`design/08-security-privacy.md`): touched, for the better. Less goes to the AI than before. `/ai` and `/privacy` say so from the same release.

## Goals

1. **No automatic draft from a private event** (Andrew): not from a scan, a backfill, a rule, the name rule or "Apply to past days".
2. **It can be picked by hand** (Andrew). It is in "New entry from Google Calendar" with the small label "Private in Google", and picking it makes an entry as for any event.
3. **Its text isn't sent to the AI unless a person picked it.**
4. **Declined events are as before** (Andrew).

## Non-goals

- A setting. Someone who wants the entry picks the event, or takes the mark off in Google.
- Hiding an entry made from a private event from the people in the diary. Drafts are only for people who can edit, and publishing is the parent's choice.

## Anti-goals

- A draft the parent has already seen disappearing because the event was marked private later.
- Telling anybody that a private event was skipped.

## Constraints

- Google's `visibility` is `default`, `public`, `private` or `confidential` ("provided for compatibility reasons"; the same as private): <https://developers.google.com/workspace/calendar/api/v3/reference/events>.
- **A calendar whose events are private by default can't be recognised.** Its events say `default`, "uses the default visibility for events on the calendar", and nothing in the API that we found says what that is. They are treated as ordinary events. A calendar is read only when it is the main one or the owner ticked it.
- Somebody else's private event arrives without title or details.

## How it works

**The mark is stored** with the event (`payload.visibility`). It wasn't before, so nothing stored could tell. Migration 0058 clears the sync tokens, and each diary's next scan reads the last 90 days and the next 90 again and learns the marks. 
**No mark yet means it may be private** (the lead, 2026-12-24). Until its calendar has been read, a stored event is held back like a private one: no rule, name rule, past choice or "Apply to past days" makes a draft from it, no automatic redraft sends it, and rule suggestions leave it out. It can be picked by hand. It keeps its turn: the first read that succeeds brings the mark, and the same scan runs the rules on it. Google leaves `visibility` out for its default, so a read stores `default`; only an event that hasn't been read since the upgrade has none.

- **A lost Google connection:** events already stored that end from then on make no drafts until the owner reconnects. Then those of the last 90 days get their turn (30 days for the name rule).
- **Events older than 90 days** at the first read stay unmarked. They have already been through the rules. "Apply to past days" skips them until a backfill has read them again, and rule suggestions don't use them as examples.
- **After a rollback and a new upgrade** the older release has stored events without the mark and 0058 doesn't run again. The next scan notices them (`calendar_sync._never_asked_about`: any of the last 90 days or the next 90) and reads their calendar whole once, instead of only what changed. One that Google no longer has is marked `unknown`, so the calendar isn't read whole at every scan; it stays held back and can be picked by hand.

A full read now also asks Google for deleted events (`showDeleted`). Without that, an event deleted between the last scan and the upgrade would stay stored for ever, as could already happen when a token expired.

| Case | What happens |
|---|---|
| Private in one of the diary's calendars, not in another | Private (call). A missing draft can be picked; a sent one can't be taken back |
| Someone else's, without title or details | Not in the picker (call): there is nothing to write from |
| Becomes private after its draft exists | The draft stays, and is never redrafted by the app (call) |
| Becomes private in the seconds before its first draft | The entry gets the plain list of events, which no AI sees (call) |
| On an entry with other events | An automatic redraft leaves out the private one and its copies (call) |
| Private only in a calendar whose copy isn't on the entry | The same: its copy isn't sent in an automatic redraft (call) |
| A rule's draft with an event that has no mark yet | No automatic redraft: the text stays, and one with no text gets the plain list. Once the mark is there and it isn't private, the first draft is written (call) |
| Its copy in another calendar has no mark yet | No draft until that calendar has been read. One that can't be read any more holds up only its own copies, until it is unticked (call) |
| "Regenerate" pressed on an entry with a private event | The event is sent (call): a person asked about this entry |
| Made public later | The rules look at it again at the next scan (call) |
| Picked by hand | An entry as for any event; later edits in Google redraft it as today. "Always add ...?" isn't asked, because no rule takes private events |

**What the AI gets otherwise.** A draft's prompt holds only the events on its own entry; there is no context from other entries of that day. Rule suggestions send titles and places of events on published entries: private ones are now left out, also those picked by hand, and so is every copy of one in another calendar (call), because no rule would take them.

**Where a private event's text does go to the AI**, because a person chose it: the draft of an entry made by picking it, later automatic redrafts of that entry, and "Regenerate" on any entry it is on. Nowhere else.

**The past choice** (row 79) skips private events, so they take none of the 5 places.

## Approaches

- **No rule matches a private event: chosen.** One line in the function every path already asks. A new path can't forget it.
- Not storing them. Then they can't be picked.
- A check in each path. Six places to keep the same.

## Verify

- A private event that matches a rule makes no entry in a scan or a backfill, and is in the picker with its label. Picked, it is drafted.
- A declined event is drafted.
- An event marked private after its draft: the text stays, and the AI isn't called again until a person asks.
- 2 private and 7 ordinary past matches: the newest 5 ordinary ones are drafted.
- An event stored without the mark gets it at the next full read.
- The connection is lost at the upgrade and a stored event ends: no draft, no AI. After the first read an ordinary one is drafted and a private one isn't.
- An event Google sends without `visibility` is stored as `default`, new or already stored, and is drafted.
- A meeting private in one calendar and unmarked in another, picked and published: neither its title nor its place is in what rule suggestions send.

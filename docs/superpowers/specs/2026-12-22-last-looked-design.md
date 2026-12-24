# When each person last looked (Sharing page)

Status: **the feature is approved, "only on paid tiers" (2026-12-22, as given to the builder by the lead session; the tracker row follows).** The design below is the builder's.

"Lead" marks what the lead session fixed in the task. "Call" marks what the builder filled in. Andrew can change either.

## Why

The core goal (`design/00-vision.md`) is that a few chosen people see the diary. An entry nobody sees has only done half its job. Today the parent can't tell a grandmother who reads every day from one who lost the link a month ago, so nobody helps her.

## Goals

1. On a diary's Sharing page, the owner sees beside each person how recently they looked at that diary (Lead: coarse words only, never a time of day):

   | Shown | Means |
   |---|---|
   | Last looked: Today | the current day |
   | Last looked: This week | 1 to 6 days ago |
   | Last looked: Earlier this month | 7 or more days ago, in this calendar month |
   | Last looked: Not this month | before that (call: none of the four suggested words is true for this) |
   | Last looked: Not yet | never since joining |

   Days are the diary's own (its time zone), both for the look and for the owner's "today" (call).
2. Plus and Family only (Lead). On Free the API sends nothing, and the page has at most one quiet line saying which plans have it. The line is left out when the page already shows the people-limit note (call).
3. The people it is about can know (Lead): one plain sentence before accepting an invite, the same in Profile, and the public `/privacy` page.

## Non-goals

- Which entries someone read, how often, how long, on what device, or a history. Only the latest day is kept.
- Any email, bell notice or reminder, to the owner or to the person.
- Anyone but the owner seeing it: not editors, not other members, not the admin panel.
- An off switch for the person looked at (see "For Andrew").
- Pending invites: the page already lists them as invites, with their expiry.

## Anti-goals

- A parent checking up on family. The words are too coarse for that, and nothing prompts anyone to look.
- "Not yet" beside someone who reads the diary. The parent would help someone who isn't stuck.

## Constraints

- **Owner only, on the server.** `GET /v1/diaries/{id}/permissions` already refuses everyone else (403 for members, 404 for outsiders).
- **The plan is the owner's**, checked where the answer is built (`PlanLimits.last_looked`). The API sends one of five words or null, never a date.
- **Leaving or being removed** deletes the `diary_permissions` row, and the day with it. So does deleting the diary or the account. Someone who comes back starts at "Not yet". After a hand-over the new owner sees the other members' words, and the new owner's own row is gone.
- Recording it must never stop someone reading: the page sends it once the entry or diary is on screen, and ignores a failure.

## What was already stored, and why it isn't enough

`diary_permissions.entries_seen_at` (row 121, 2026-12-18) already holds an exact time per person per diary, for "new entries". Two endpoints move it:

| The person | `entries_seen_at` | Right for this? |
|---|---|---|
| opens the diary | that diary, now | yes |
| opens the Feed | **every** diary shared with them, even one with no entry on the page | too generous |
| opens one entry (from the bell, or a link) | **not moved** | **wrong: a reader could show as "Not yet"** |

Neither can be fixed in place: if opening one entry moved it, the other new entries would stop being new; if the Feed moved only the diaries on the page, the Feed's counter would not clear.

## Approaches

- **A new day column, `diary_permissions.last_looked_on` (migration 0066): chosen.** A date, not a time, so nothing finer is kept for this purpose. Written by all three ways in, at most once a day, and never moved back:
  - opening the diary (`POST /diaries/{id}/entries/seen`, the existing call);
  - opening one entry (`POST /diaries/{id}/looked`, new, sent by the entry page);
  - opening the Feed (`POST /feed/seen`, the existing call): the diaries with an entry on the first page. Older pages loaded by hand don't count (call; it errs on the side of an older word).
- Use `entries_seen_at` as it is. No migration, but wrong in the two ways above.
- Record it when the server sends an entry. No new call, but reading would then write, and a failed write would stop someone reading.

**People already in a diary (call).** The migration fills the day from `entries_seen_at`. Someone who joined before that was kept (before 2026-12-19) and hasn't been seen since gets the day they joined, because accepting an invite opens the diary. Left empty, everybody would wrongly say "Not yet" on the first day. The effect: on that first day the owner sees a coarse word for a look that happened before the feature existed. `/privacy` says so.

**On Free the day is still kept (call).** Otherwise everyone would wrongly say "Not yet" on the day the owner upgrades. The exact time was already kept on every plan.

## Weighed against the core goal

- **The family sees it: serves.** The parent notices who is stuck.
- **Less effort: neutral.** Nothing to set up, nothing to do.
- **Private and deliberate: costs a little.** One person's behaviour is shown to another. Kept small: one coarse word, owner only, told to the person it is about.
- **True: neutral** for entries. The words themselves must be true, hence the new column and "Not this month".

## Promise to families

**Touches it.** Nothing goes to a third party, the AI gets nothing, and nothing is emailed, so no off switch is required. What another person can learn does change, so:

- `/privacy` gains "Who can see when you last looked at a diary", says the day is kept, and its "Last changed" date is the day it ships. That text is its own commit, so it can go live before the rest ("a change appears on this page, with its date, before it takes effect").
- `/ai` and `AI_TERMS_VERSION` don't change: `/privacy` sends there only changes to what the AI is sent or who receives data, and this is neither (call).
- The invite page says, above "Open diary": "The person who keeps this diary may see roughly when you last looked at it, like “Today” or “This week”, but never the time."
- Profile says the same about diaries shared with you.

"May", because on Free they can't, and a member isn't told the owner's plan.

## For Andrew

Should a family member be able to turn this off for themself? Recommended: no. It is coarse, they are told, and "Hidden" beside a name says more than "This week" does.

## Verify

- Opening the diary, one of its entries, or a Feed page that shows it: "Today" on the owner's page. A diary with nothing on the Feed page isn't touched.
- Each word at its edges: 0, 1, 6 and 7 days; the first of a month; a year end; both sides of midnight in the diary's time zone.
- Free: null for every person and one quiet line. Plus and Family: a word for each. A downgrade takes it away at once.
- An editor and a viewer get 403, an outsider 404, and no answer holds a date.
- Removed and invited again: "Not yet".
- Migration: each kind of existing row, down and up again.
- After deploy: on a throwaway account, accept an invite and read the owner's answer; `SELECT last_looked_on IS NULL, count(*) FROM diary_permissions GROUP BY 1`.

# The child's age on each entry

Status: **building.** Approved by Andrew 2026-12-22 as an optional feature, as relayed by the session that leads this work.

"Call" marks what Claude filled in and Andrew can change.

## Why

A family reading "Swings at Maple Park" two years from now asks "how old was she then?". The app knows the day; one birth date lets it answer on every entry, old and new, without the parent typing anything again.

## Goals

1. **One optional birth date per diary**, in the diary's settings and on the New diary form. Empty means nothing changes anywhere. Nobody is reminded or asked for it.
2. **The age beside the date**, on the entry's page and on the Feed card: "Saturday, May 16, 2026 · 3 years, 2 months". Everyone who can see the entry sees it.
3. **Only arithmetic** on the entry's own date. The AI is never involved.
4. **The settings line** under the field: "Shows how old they were on each entry, to everyone who can see it. The AI never gets it."

## What it says (call)

| On the entry's date | Text |
|---|---|
| Before birth | nothing |
| The day of birth | Born today |
| Days 1 to 13 | 5 days old |
| Day 14 until 2 months | 7 weeks old |
| 2 to 23 months | 14 months old |
| 2 years and up | 3 years, 2 months; with no months over: 3 years old |
| A birthday | 1st birthday today |

- One-part ages say "old", because "5 days" next to a date range reads as how long the trip was.
- **Month ends and February 29.** A month or year is complete on the same day of the month, or on the month's last day when it has no such day. A child born on February 29 has their birthday on February 28 in other years, and on the 29th in leap years.
- **Entries over several days** use the age on the first day. When a birthday falls on any of the days it says "1st birthday", without "today". When the birth itself falls in the range, it says "Newborn".

## Who gets the date

- **Only the diary's owner is sent the birth date.** The settings are the owner's alone (saving them refuses editors), so an editor has no use for it. Members get `null`, the same way as the home coordinates (TR-20). (call)
- **Everyone else gets the finished text**, worked out on the server. It still tells them something: a birthday entry gives the birthday, and family can count back from an age. That is the feature; what is avoided is handing every phone a child's exact birth date as data.

## Diaries that aren't about a child (call)

The field shows only when the diary is about "My child". Choosing someone else and saving deletes the stored date, so nothing is kept that nothing uses. The server refuses a birth date for any other diary, and shows no age for one. "Someone else" (a grandchild, a niece) is left out for now; letting it in is one line on the server and one in the form.

## Refused dates

After today in the diary's time zone, or more than 100 years ago (a slip such as year 0203). The form says so under the field, and the server refuses it whatever the form does.

## Non-goals

- Several children in one diary. Age in the diary's own list of entries, in emails, on invitations, wish lists or sent photos. Birthday reminders. Growth charts.
- Working out the birth date from calendar birthdays.

## Anti-goals

- The date or the age reaching an AI prompt, a log line, telemetry or an email.
- A parent feeling they left something undone by skipping it.

## Constraints

- `diaries.birth_date`, a nullable date, added by migration 0064. The previous release ignores it, so rolling the app back needs no downgrade.
- **Deleting:** it is a column of the diary, so it goes with the diary and with the account.
- **Hand-over:** it stays with the diary; the new owner sees it in settings and can remove it.
- **Trash:** restoring a diary brings it back.
- **Exports:** there is no settings export today. When `GET /v1/auth/me/export` is built it must include it (noted in `design/08-security-privacy.md`). The nightly encrypted backup holds it like every other column.
- No added query per entry: the diary is already loaded, and the Feed reads the diary in the one query it already makes.

## Approaches

- **The server sends finished text: chosen.** One rule for web and phone app, and members never get the date.
- The server sends a number of months. Each app then words it, and days, weeks and birthdays need more numbers.
- The browser works it out from the birth date. Simplest, but every member's device gets a child's birth date.
- Store the age on each entry. Goes stale when the entry's date or the birth date changes.

## Weighed against the core goal

- **Less effort:** serves it. One field, once, optional.
- **The family sees it:** serves it. It is written for them.
- **Private:** a small cost. The app holds one more fact about a child, and members can work out the birthday. Only the owner can add it, and the line under the field says who sees the age.
- **True:** serves it. Arithmetic on the entry's date; nothing is guessed.

## Promise to families

**Touches it lightly.** Nothing goes to a third party and the AI gets nothing new, so no off switch is needed; leaving the field empty is one. The app does hold a new kind of data about a child, so two public pages say so with the release: `/ai` lists the birth date among what the AI is never sent, and `/privacy` lists it under "What we collect", with who sees the age and who sees the date.

## How we'll know it works

- An owner sets a birth date; the entry page and a viewer's Feed card show the age; no answer to a viewer or an editor contains the date.
- Changing an entry's date changes its age at once. An entry before the birth shows none.
- A future date, year 0203, and a date for a diary about "Myself" are refused; removing the date removes every age.
- `test_ai_input_is_pinned.py` fails if the date or the age appears in a prompt, and no code that reaches the AI names the column.
- Telemetry and logs of a settings save hold no date.
- Migration 0064 goes up, down and up.

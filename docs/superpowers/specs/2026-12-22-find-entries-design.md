# Finding an entry again: month view and search (backlog P-7, P-5)

Status: **draft, not yet seen by Andrew.** Built in the autonomous run that started 2026-12-22.

Every choice here is a "call": Claude filled it in and Andrew can change it. Nothing in this page was decided by Andrew, except where a repo document is named.

## Why

The core goal (`design/00-vision.md`): the family sees the diary. Today a diary is one long list, newest first, 20 at a time. Finding "that day at the zoo last spring" means pressing "Load older entries" again and again. The older the diary gets, the less of it anyone can reach.

Two ways to look for a day: you know **when** it was (month view), or you know **what** it was (search).

## Goals

1. **Month view**, reached from the diary page.
   - Days with entries are marked. An entry over several days marks each of its days.
   - Tapping a day opens its entry. When a day has several, a short list opens under the month.
   - It opens on the newest month that has an entry, not on today: a diary nobody touched for a while would otherwise open empty.
   - Previous and next month, one at a time, stopping at the first and the last month with an entry. "Go to month" jumps straight to any month an entry starts in, because five years of diary is 60 taps.
   - The month is in the page's address, so the browser's Back from an entry returns to the same month.
2. **Search**, a box on the diary page.
   - Looks in the title and the text of that diary's entries. Every word has to be there, in any order, in any part of a word: "swing" finds "swings".
   - Capitals, accents and curly quotes don't matter: "jose" finds "José", and "Emma’s" typed on an iPhone finds "Emma's".
   - Results replace the list while you search, newest day first, each with its date, title and the words around the first match. At most 50; when there are more, it says so and suggests another word.
   - Opening a result and coming back brings the search back.
3. **Who finds what**, decided on the server.
   - A viewer finds published entries only. Nothing tells them a draft exists: not a mark, a month in the list, how far the arrows go, a count, or "there are more".
   - The owner and editors also find drafts, marked as drafts, whichever of Published, Draft and All is chosen on the diary page.
   - An editor whose owner is no longer on Family finds what a viewer finds, as everywhere else.

## Non-goals

- **Favourites.** See Approaches: left out.
- **Tags** (P-5). They only work if someone tags every entry, and this diary is meant to be barely touched.
- Searching all diaries at once, the Feed, comments, places, events, guests' names or the AI's waiting suggestion.
- Highlighting the words found. Filters by date, person or place. Saved or recent searches.
- "On This Day" (P-1).

## Anti-goals

- A viewer learning that something is unpublished.
- Search words ending up in a log, in telemetry, in an address, or in the browser after the tab closes. What a parent looks for about their child is as private as the diary.
- One more setting.

## Constraints

- **No new tables, columns, index or migration.** `ix_entries_diary_entry_date` (diary, date) already narrows both to one diary.
- **Search words travel in the request body, never in the address.** The API's access log and Caddy's both record the address with its query string (`app/core/redact.py` and `deploy/caddy/Caddyfile.tmpl` only hide link tokens). For the same reason the web page does not put them in its own address. The month is in the address: it says nothing private.
- Database errors never print values (row 78), and telemetry replaces every value in a query with `?` (row 81). Words are sent as query parameters, so both hold for them; a test checks each.
- `%`, `_` and `\` are ordinary characters. Up to 200 characters; longer is refused, and the box stops there. The page never stores the words: they stay in the tab's memory for coming back from a result, and a reload or sign-out forgets them. Up to 10 different words are looked for one by one; a longer text is looked for as it stands, so a pasted sentence can't turn into a hundred searches.
- An entry's date is a plain date in the diary, so the month never shifts with the reader's time zone.
- Works at 360 px, in light and dark, by keyboard and with a screen reader: the month is a real table with day names as headers, only marked days take a tap or a Tab stop, and each says its date, how many entries and whether one is a draft. A draft's mark differs in shape, not only in colour.
- A deleted entry, or a deleted diary, is not found. Nothing is stored, so deletion has nothing new to clean up.

## Approaches

**Search**
- **Look for the words in the text itself, with plain Postgres functions (`strpos`, `lower`, `normalize`): chosen.** No wildcards, so nothing to escape. Works in any language and inside words. It reads every entry of the one diary each time, which is fine at this size; a test keeps 5,000 entries (13 years, one a day) under 5 seconds on GitHub's shared machines. If a diary outgrows it, an index can be added without changing what is found.
- `ILIKE`: the same, but `%`, `_` and `\` have to be escaped.
- Postgres full-text search: needs one language per diary, skips words such as "the" and "after", and doesn't find a half-typed word. Better ranking, which a list ordered by date doesn't use.
- `pg_trgm` or `unaccent`: come with `postgres:16-alpine`, but each has to be switched on in the database, for speed we don't need yet.

**Month view**
- **Its own small endpoint: chosen.** Dates, titles and status for one month, in two queries.
- The existing list with `from` and `to`: loads photos, events and AI details for every entry, stops at 100, and misses an entry that began the month before.

**Favourites: left out.** A star is only useful once somebody has gone through the diary starring things, which is the chore the core goal rules out; and we'd have to decide whose star it is. The family already marks the entries they love: a ❤️ on an entry (row 122). If "the best ones" is ever wanted, for a yearbook say, it can come from reactions without anyone doing anything new.

## Weighed against the core goal

- **Less parent effort:** nothing to set up or keep up. Two more things on the diary page, which is a small cost.
- **Family sees it:** the main gain. Old entries can be reached, by grandparents too.
- **Private:** no one sees anything they couldn't already open. The rule about drafts is on the server.
- **True:** entries are shown as written; nothing is summarised.

## Promise to families

**Doesn't touch it.** No new third party, nothing new to the AI, nobody new sees anything, and search words are not kept. No change to `/ai`.

## Releases

Two pull requests, the second on top of the first. Each can ship alone, in this order.

1. Month view.
2. Search.

## Docs to change once it works in production

`design/03-api-surface.md` (two endpoints), `docs/BACKLOG.md` and `COMPETITION.md` (P-5, P-7).

## Verify

**Month view**
- A viewer's month with a draft in it looks exactly like the same month without the draft: same entries, months, first and last month. Same with a deleted entry. Someone outside the diary gets the same 404 as today.
- An entry from 30 January to 2 February is marked on 30 and 31 January and on 1 and 2 February.
- Without a month, a diary whose last entry was in March opens on March; an empty one opens on this month.
- On a 360 px phone: nothing sticks out, a day with one entry opens it, a day with two shows both, Back returns to the same month.
- By keyboard: Tab reaches the arrows, then marked days only.

**Search**
- A word in the title, in the text, in part of a word, with another capital or accent. Two words that are only in different entries find nothing.
- `%`, `_` and `\` find only entries that contain them. 201 characters are refused.
- A viewer searching for a draft's words gets the same answer as for words that are nowhere.
- After a search, the words are in no log line and in no exported span.
- 5,000 entries in one diary: 50 results, and still quick.
- Words that are only in an entry's calendar event, its place or the AI's waiting version find nothing, for the owner either.

# On this day (backlog P-1)

Status: **built with defaults, 2026-12-22.** Andrew has not reviewed it. "Lead" marks a default the coordinating session set; "call" marks what the builder filled in. Andrew can change either.

## Why

The core goal (`design/00-vision.md`): the family sees the diary. Today an entry is read in the week it is published and then sinks. "On this day" brings an old one back by itself, on the day it means something, with no work for anyone. Day One gives this away free (`COMPETITION.md`); the backlog calls it "cheap; high retention value".

## Goals

1. **A small card at the top of the Feed** (lead), about the diaries other people share with you, **and at the top of the entries on your own diary's page** (lead).
   - Heading "On this day". One row per entry: its first photo, its title, "1 year ago", and in the Feed the diary's name. Tapping the row opens the entry.
   - Closest year first (lead). Three rows, then "Show 4 more" (call): the card stays small, and the oldest memory, often the best one, is never dropped without a word.
   - Nothing to show, still loading, or it failed: no card at all (lead). Never an empty state.
   - On the diary page it makes way while someone is searching, like the list below it (lead).
2. **Which entries.** Published ones only, for everyone, the owner and editors too (lead).
   - "Today" is today in the diary's time zone (lead), not the reader's: it is the diary's day.
   - An entry over several days counts on each of its days (lead), once, with the closest year.
   - **29 February** (call): in a year without one, those entries show on 28 February, beside the 28th's own. In a leap year they show on the 29th only.
3. **"A month ago today", only until the diary has a past** (call). When there is nothing from an earlier year, the same card can say "A month ago today". To keep it special, all of these must hold:
   - The diary has no published entry from a year ago or more. Once it has one, this never shows again.
   - The entry has a photo.
   - It starts on that day, and is the first such entry of its week (Monday to Sunday), so a diary shows this on at most one day a week.
   - In the Feed, no other diary has something from an earlier year today: one card, one heading.
   - The same day number a month back, or nothing: 31 March has no "month ago".

## Non-goals

- Recaps, year in review (AI-3, AI-5), and any AI.
- Notifications, email, a line in the weekly round-up, a settings switch.
- Hiding one memory. The owner can unpublish an entry, as today.
- The card on the diary page of someone it is shared with (call): they get it in the Feed, and twice is less special.
- "On this day" for a day other than today.

## Anti-goals

- A box people learn to skip, because it is always there.
- Showing anyone an entry they could not already open.
- Slowing the Feed or the diary page, or breaking either when this fails.

## Constraints

- **Same access as the Feed** (row 121): the Feed's own rule (`feed_conditions`) decides, read fresh each time, so a removed person gets nothing on their next load. For one diary, the diary page's own check; an outsider gets the same 404.
- The answer holds: entry and diary ids, the diary's name, the dates, the title, one photo id and how many years. No story text, place, coordinates, events, AI details or email addresses. Pictures load through the app's own photo address, thumbnail size, with its own access check.
- A fixed number of queries, however many diaries there are, and none of them inside the Feed's own request.
- Nothing is stored, so there is nothing to delete with a diary or an account. No migration: the index on diary and date already serves it.
- 360-pixel phones, light and dark, with the styles the app already has.

## Approaches

**Before a year has passed (call).**
- **A. "A month ago today", limited as above: chosen.** The family sees the feature in the diary's second month, and it retires itself.
- B. Nothing until there is an entry a year old. Purest, but a new family would see nothing for up to a year, which is when they decide whether the app is worth keeping.
- C. A month ago, whenever there is an entry. A family writing three or four a week would see it most days, about things they still remember. It would teach them to skip the card before the real one arrives.
- D. Only on a set weekday. Simple, but a Sunday is always a midweek day a month earlier, so a diary of weekends would never show anything.

**Where the card gets its entries (call).**
- **Its own small request, sent beside the Feed's: chosen.** If it fails or is slow, the Feed is untouched.
- Inside the Feed's answer. One request fewer, but every "Show new entries" would do the work again, and a fault here would take the Feed down.

**Finding them (call).**
- **Read from the entries on request: chosen.** Unpublish, delete or remove someone, and it is right at once.
- A nightly job that prepares each person's card. Needs a table, clean-up in all those cases, and a run per time zone.

## Weighed against the core goal

- **Less parent effort:** serves it. Nothing to do, nothing to set.
- **Family sees it:** the main gain. Older entries get read again, and the Feed has something in it on a quiet day.
- **Private:** no change. The same people, the same entries.
- **True:** no change. The entry's own title and dates; "1 year ago" is arithmetic, and no text is written.
- **Cost:** the card pushes the newest entry down a little on the days it shows. A sad day can come back too; only entries the family chose to publish can.

## Promise to families

**Does not touch it.** Nothing goes to a third party, the AI gets nothing, and nobody sees anything they could not see before. `/ai` does not change.

## How we'll know it works

- An entry from this date last year shows for the owner on the diary and for a member in the Feed. A draft, a deleted entry, one from a diary in the trash, and one from a diary not shared do not. After removal, nothing.
- The date turns over at midnight in the diary's time zone, for two diaries in different zones in one Feed.
- 28 and 29 February, in leap and other years. An entry from 30 December to 2 January.
- "A month ago today" appears for a young diary, not for an entry without a photo, not twice in a week, and never once the diary has an entry a year old.
- The number of queries is the same for one diary and for four.
- No coordinates, place, story text or email address in the answer.
- Jest for the card and both pages; Playwright at 360 pixels in light and dark.
- After the deploy: with a throwaway account on production, an entry dated a year ago is published and comes back from the API.

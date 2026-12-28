# Special days: suggest an entry (row 140)

Status: **part 1 (the holidays) and part 2 (the child's own days) built on 2026-12-27, not released; phone notices are not built.** What the build changed is under "Changed while building". Andrew answered both open questions on 2026-12-25: the 12 starting days, and how long a day is offered.

"Andrew" marks what he decided on 2026-12-25. "Call" marks what Claude filled in; he can change any of them.

## Why

Andrew: "suggest entries to add based on the day? E.g birthdays and Christmas Eve and Christmas Day on 12/24 and 12/25. Give people to ability to permanently disable specific ones if they don't observe."

The days a family most wants to look back on are often the ones with nothing in the calendar: nobody makes an appointment for Christmas morning. Today those days leave no entry unless the parent thinks of it.

## Goals

1. **On a special day, offer an entry for it** (Andrew). One tap makes a draft with the date and the title filled in and opens it, ready for photos and words.
2. **Turn off any single day for good** (Andrew), from the suggestion itself or from a list, and turn it back on from the list.
3. **Two places: the diary page and the bell** (Andrew). No email (Andrew). Phone notices later (Andrew).
4. **Holidays are chosen per account, a birthday per diary** (Andrew).

## The list

50 days, 12 of them on to begin with (Andrew agreed to the 12). Everybody starts with the same 12, whatever their name, place or calendar says: the app never guesses what a family observes. The rest wait in the list, one tick away.

Why not all 50 on: that is nearly one a week, mostly for days a family doesn't keep, and turning off 38 is a chore.

**On to begin with (12)**

| Day | When | 2027 |
|---|---|---|
| The child's birthday | the diary's birth date (PR #295) | |
| New Year's Day | January 1 | Fri Jan 1 |
| Valentine's Day | February 14 | Sun Feb 14 |
| Easter Sunday | moves | Sun Mar 28 |
| Mother's Day | second Sunday of May | Sun May 9 |
| Father's Day | third Sunday of June | Sun Jun 20 |
| Fourth of July | July 4 | Sun Jul 4 |
| Halloween | October 31 | Sun Oct 31 |
| Thanksgiving | fourth Thursday of November | Thu Nov 25 |
| Christmas Eve | December 24 | Fri Dec 24 |
| Christmas Day | December 25 | Sat Dec 25 |
| New Year's Eve | December 31 | Fri Dec 31 |

**Off until ticked (38)**

| Group | Days, with the 2027 date where it moves |
|---|---|
| The child (2) | Half birthday · Each month of the first year ("5 months old") |
| Around the year (10) | Martin Luther King Jr. Day (Jan 18) · Groundhog Day, Feb 2 · St. Patrick's Day, Mar 17 · April Fools' Day, Apr 1 · Earth Day, Apr 22 · Memorial Day (May 31) · Juneteenth, Jun 19 · Labor Day (Sep 6) · Grandparents Day (Sep 12) · Veterans Day, Nov 11 |
| Christian (7) | Three Kings Day, Jan 6 · Orthodox Christmas, Jan 7 · Ash Wednesday (Feb 10) · Palm Sunday (Mar 21) · Good Friday (Mar 26) · Orthodox Easter (May 2) · St. Nicholas Day, Dec 6 |
| Jewish (6) | Purim (Mar 23) · First night of Passover (Apr 21) · Rosh Hashanah (Oct 2) · Yom Kippur (Oct 11) · Sukkot (Oct 16) · First night of Hanukkah (Dec 24) |
| Muslim (3) | First day of Ramadan (Feb 8) · Eid al-Fitr (Mar 10) · Eid al-Adha (May 17) |
| Hindu, Sikh and Buddhist (5) | Holi (Mar 23) · Vaisakhi (Apr 14) · Raksha Bandhan (Aug 17) · Vesak (May 20) · Diwali (Oct 29) |
| More traditions (5) | Lunar New Year (Feb 6) · Nowruz (Mar 20 or 21) · Mid-Autumn Festival and Chuseok (Sep 15) · Day of the Dead, Nov 2 · First day of Kwanzaa, Dec 26 |

- **It is a US list** (call). Mother's Day and Thanksgiving fall on other dates elsewhere. Other countries wait until a family there uses the app.
- **Dates that follow the moon can be a day off**, by country and community, the Eids and Ramadan most. The parent can change the entry's date.
- **Checked:** the moving dates above were worked out on 2026-12-25 with public libraries (`holidays` 0.111, `convertdate` 2.5.1, `python-dateutil`), not taken from memory. Before building, check the Muslim, Hindu and Buddhist ones against a US calendar for each.

## What the parent sees

**On the diary page**, a small card above the entries, in the same place as "On this day":

> **Christmas Eve**
> Add an entry for Thursday, December 24?
> [ Add entry ]  Not this year · Don't suggest again

- **When:** on the day itself and the 3 days after it (Andrew), so 4 days in all: Christmas Eve is offered December 24 to 27. Days are counted in the diary's time zone. Few people write on the day itself.
- **Not when the diary already has an entry covering that day**, whether a draft, published or "Just for us" (call). A calendar event that already made one counts.
- **Two at once** (Christmas Eve and Christmas Day on the 25th) share one card, a row each, newest first (call).
- **"Not this year"** hides it until next year. **"Don't suggest again"** is for good. Both answer in place with Undo (call).
- **Plain words, no "Happy …!"** (call). The list has solemn days (Yom Kippur, Memorial Day), and Mother's Day is a hard day for some.
- **Birthday:** "Emma's birthday", or "Birthday" when the diary has no name. Born on February 29: February 28 in other years, as in #295.
- **Not on a read-only diary**, where no entry can be made (call).

**In the bell**, one line per day, not one per diary (call): "It's Christmas Eve. Add an entry?" It opens the diary, or the list of diaries when more than one has no entry for that day. A birthday line names its diary. The line goes by itself when the card would. "Diary notifications" in Profile turns off the bell's lines and leaves the card.

**Who:** the owner and editors, never a viewer. Each person's choices are their own (call): if one parent turns Easter off, the other still sees it.

**The list** is a page, Profile → Special days: the groups above with a checkbox each. The birthday, half birthday and months of the first year are in the diary's settings, under the birth date.

## What the AI does

Nothing by itself. The tap makes an ordinary handmade draft: no AI call, and it uses none of the month's AI drafts. Checked in `workers/llm.py`: an entry with only a title has nothing to draft from, so no text can be made up from "Christmas Eve" alone. Once the parent has written something, the AI button works as on any entry.

**The birthday title must not reach the AI.** #295 puts on `/ai` that the AI is never sent the child's birth date. "Emma's birthday" next to the entry's date gives away its day and month, and the title is sent when the AI polishes a parent's text. So the prompt leaves out a title that is still the app's own birthday, half birthday or month title. If the parent rewrites the title, it is their own words, and sent like any other.

## Open pull requests this touches (read 2026-12-25)

| PR | What it means here |
|---|---|
| **#295** child's age | **Birthdays need it.** It adds the birth date, only for diaries about "My child", and only the owner is sent the date. An editor would get the finished suggestion, which tells them no more than the ages already do. |
| **#309** review drafts from the bell | Changes where a bell line leads (`Bell.tsx`). Build the new line on top of it. |
| **#283** choose calendars | A parent may tick a holiday calendar in Google. Its events are ordinary events: if a rule makes an entry from one, the suggestion stays away. Never read the ticked calendars to guess what a family observes. |
| **#296**, and the stack #249, #285, #250, #283, #288 | All change Profile and `/privacy`. Expect to merge main in, not to redesign. |
| **#249**, **#285** deleted accounts | A restored account must have its choices back. They go only when the account is erased. |
| **#311** AI numbers | Sets the pattern: metric labels are fixed words. Never a day's name in one. |
| **#310** photo storage | A full account can still write entries, so suggestions stay. |
| #284, #308, #150 | Nothing. |

Several of these add database migrations (0050, 0051, 0058, 0064, 0066, 0068). Take the next free number when this is built.

## How it works

- **The days are code**, not a table: a key, a name, a group, a rule for its date, and whether it starts on. Fixed dates, "second Sunday of May" and both Easters are worked out (`python-dateutil`, already installed). Days on other calendars come from a small checked-in table for 2027 to 2036. A test fails when less than a year of it is left.
- **One new table, `special_day_choices`:** person, diary (only for the child's days), the day's key, on or off, and the last year "Not this year" was tapped. Only what differs from the start is stored. It goes with the account, and a child's day with its diary.
- **Suggestions are not stored.** They are worked out on each read, like the bell and "On this day", so one disappears by itself once an entry exists.
- **The card has its own request**, so a fault there can't break the diary page.
- **The day's key travels in the request body, never in the address**, because addresses end up in logs.

Approaches weighed:

- **Suggest, and create on a tap: chosen.**
- Create the draft by itself. Less effort when it is right, but it leaves empty drafts on days nobody wrote about, and each is a chore to delete.
- Use the `holidays` library in the app. Less to keep up to date, but its US list lacks most of the days off to begin with (Eid, Diwali, Purim); those would have to be gathered from other countries' lists, whose dates differ. Good for making and checking the table.
- Ask at sign-up what a family observes. More exact, but one more question for a busy parent, and a direct one about religion.

## Weighed against the core goal

- **Almost no effort:** serves it on days the calendar is silent, and costs a little on days it isn't wanted. That is why 12 and not 50, and why "Don't suggest again" is on the card itself.
- **The family sees it:** serves it. These are the entries grandparents look for.
- **Private:** a real cost, below.
- **True:** serves it. The app states the date's name, never that the family celebrated.

## Promise to families

**Touches it: this is new stored data, and it can hint at a family's religion.** Turning on Eid or turning off Christmas both say something.

- Kept only in our database and its encrypted backups. Never sent to the AI or any third party, and never in logs, telemetry, the admin panel or an email.
- Other people in the diary never see someone's choices.
- `/privacy` says so before it ships, for Andrew to approve: "Which special days you turn on or off, so we suggest the right ones. Only you see this."
- `/ai` needs no change while birthday titles stay out of the prompt.

## Changed while building (2026-12-27)

- **Dates checked against published US calendars.** Five of the 2027 dates in the tables above moved a day earlier: Eid al-Fitr Mar 9, Eid al-Adha May 16, Holi Mar 22, Raksha Bandhan Aug 16, Diwali Oct 28. The table in the code (`services/special_day_table.py`) is the one that counts; it names its sources.
- **"Not this year" remembers the date, not the year.** Ramadan falls twice in 2030 and Eid al-Fitr twice in 2033, and New Year's Eve is still offered in January.
- **The bell says "It's Christmas Eve. Add an entry?" on the day only.** On the three days after: "Add an entry for Christmas Eve?"
- **An entry in the trash doesn't count as covering its day,** so the suggestion comes back when its draft is thrown away. "Not this year" is one tap.
- **A missing suggestion gives no secret away.** Owners and acting editors see every entry of the diary, "Just for us" included; everybody else gets the same "not found" with or without one. An editor whose owner left Family counts as a viewer.
- **"Add entry" opens the entry that already covers the day** when there is one by then: a second tap, a repeat after a lost answer, or a scan that was faster.

**Part 2, the child's own days** (calls, unless marked):

- **Each person chooses for each diary.** Only holidays were settled as "each person's own"; the same goes for a birthday, so "Only you see this" stays true on `/privacy`. If one parent taps "Don't suggest again", the other still sees the birthday.
- **An editor chooses in the diary's settings too.** They see only these boxes there, never the birth date. Profile → Special days links to each diary's settings.
- **The boxes are saved as they are ticked,** like Auto-scan on the same page, not with the form. The months' box goes away once the first year is over.
- **"Not this month"** on a month, instead of "Not this year": the next month is offered again.
- **At six months with both on, one row:** "6 months old", not "half birthday" as well.
- **Nothing on the day of birth.** The months are 1 to 11; the twelfth is the first birthday.
- **Born on a day the month doesn't have:** the month's last day, the same day the age beside an entry changes.
- **A birthday on a holiday** has a row each, the child's first. One entry covers both.
- **The bell reads "Emma's birthday today. Add an entry?"** and on the days after "Emma's birthday: add an entry?", because "It's 5 months old" is not English. Twins with a diary each get a line each.
- **A new or removed birth date forgets every skipped birthday** in that diary, for everybody: a skip holds the day and month. What is on or off stays.
- **"Not this year" is accepted only for the day on the card.** Any other answer would let an editor find the birth date by guessing.
- **The title the AI isn't sent is stored** (`entries.title_kept_from_ai`, migration 0074), not recognised by its words. So it stays out after the child's name or the birth date changes, and a title somebody typed by hand, "Emma's birthday" included, is theirs and sent like any other. When the AI, told of no title, makes one up for the parent's text, the entry keeps its own.

## Non-goals

- Reminders ahead of the day; wish lists (row 69) and invitations (row 34) cover that.
- Days a family adds itself, such as an anniversary or "Gotcha Day". A good next step (call).
- Birthdays of other people, and more than one child in a diary.
- Prompts for ordinary days (`COMPETITION.md` P-2).

## Anti-goals

- A nag: something that comes back after "no", or piles up.
- Telling a family what they ought to celebrate.

## Order of work

1. **Holidays:** the list, the card, the bell line, the Special days page. Depends on nothing; easier after #309.
2. **The child's days**: built on part 1, after #295.
3. **Phone notices, later** (Andrew). They needn't wait for the mobile app: phone notices for new entries are already built for the browser. Before adding this, `/ai` has to change first, because it says a notice tells you about a new entry "and nothing else". The notice should not name the day.

## How we'll know it works

- December 24 in the diary's time zone, no entry: the card and the bell show Christmas Eve once. On the 25th both days show. On the 28th only Christmas Day. On the 29th neither.
- A tap makes one draft with that date and title, uses no AI draft, and the suggestion is gone.
- "Don't suggest again" holds the next year and on another device; the other days still show. Ticking it in the list brings it back. "Not this year" is back next year.
- An owner with two diaries gets one bell line, not two. A viewer gets nothing, from the page or the API.
- The moving dates match published calendars for 2027 to 2029.
- The pinned AI input test fails if a birthday title or a choice reaches a prompt.
- A search of the logs after a test finds no day's name.

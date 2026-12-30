# Which entries have new comments or reactions (row 155)

Status: **approved by Andrew, 2026-12-29** (short design in the conversation). Live since the same day (#356).

**Why.** "When you go to the diary there isn't an indication of which entry/entries contain an unseen comment or reaction. The bell is the only way to find out." Today opening the diary sets `diaries.talk_seen_at`, which clears the note on its card, and nothing inside says which entry it meant.

**What the owner sees**
- A box at the top of the diary, "New since you last looked": each entry with something new, the newest first, with "2 new comments" and "1 new reaction". A line opens the entry at its comments. Three lines, then "Show all 7".
- The same marks on the entry in the diary's list.
- "Mark all as seen" in the box.

**Rules**
- An entry's marks clear when that entry is opened, not when the diary is. The Diaries page counts the same things, so the two agree.
- `talk_seen_at` stays as it is on release day, so nothing seen before comes back as new. From then on only "Mark all as seen" moves it.
- What counts: by others, since they own the diary, on entries they can talk about, and only the kinds they get notices for.
- Only the diary's owner, like the note today. The bell is unchanged and keeps its own time.

**Approaches.** (1) Remember per person and entry when it was last opened: one new table. **Picked.** (2) Mark entries until the diary is opened: no table, but the marks are gone on the second visit, also for entries never read.

**Goal and promise.** Serves "a diary his family can see privately": what they say is found. Costs one box, shown only when there is news. The time an owner last opened an entry is new data about them: only they are affected, it goes with the entry or the account, nobody else sees it, and it is never sent anywhere. `/privacy` says so in the same release.

**Not now:** marks for members and editors, the month view, search results.

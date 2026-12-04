# Name matching and the scan's count (tracker rows 77 and 31)

Short design. Andrew approved it in conversation on 2026-12-04 ("77 and 31 are good").

## Why

- **Row 77.** The name rule is the hidden default that makes entries with no rule-writing (vision point 1). When it misses an event because of the apostrophe someone typed, or cuts a name short, that day gets no entry. When it matches the wrong name, the entry is not true (point 4).
- **Row 31.** The scan panel says how many entries a scan made. Today that number leaves out entries made from events the scan has just read, so the owner is told "0" when entries were made. Each new event that has already ended is also checked against the rules twice. The row lock keeps that safe, but it is wasted work on a shared NUC.

## Row 77: what changes

1. **Apostrophes.** When any rule compares text, `'` `’` `‘` `‛` `ʼ` `＇` `` ` `` and `´` count as the same character, on both the rule's side and the event's. The comparison is `_match_string` in `apps/api/app/workers/rules.py`, which covers every op (`contains`, `contains_word`, `equals`, `not_contains`). `same_as` uses the same fold. The stored word stays as typed.
2. **Marks.** A combining mark (Unicode category M*) counts as part of a word.
   - `name_rule_word` (`apps/api/app/services/name_rule.py`) and `nameRuleWord` (`apps/web/src/lib/nameRule.ts`) keep marks at the end of the word: the end is trimmed to a letter or a mark, and the start to a letter, as now.
   - `contains_word` treats a mark next to the match as a word character, as `\w` treats letters and digits.
   - The 2-character minimum stays counted in code points, so "मी" (two) makes a rule.
3. **Scripts without spaces.** When every letter of the value is Han, Hiragana, Katakana, Thai, Lao, Khmer or Myanmar, `contains_word` matches anywhere in the text. *(My call: those scripts don't put spaces between words.)* Cost: "李明" also matches inside "李明华".
4. **Korean stays as it is** *(my call)*. Korean puts spaces between words, but endings attach to a name ("지우가"), so the name rule misses those. Matching the start of a word would make "지우" match "지우개" ("eraser"). This limit is noted in the tracker.

**Not changed.** Migration 0027 keeps its frozen copy of the old word, because it has already run. No data fix is needed: on 2026-12-04 the live site had 0 diary names with non-ASCII letters and 0 rules with an apostrophe (counts only, read-only).

## Row 31: what changes

- `sync_calendar` (`apps/api/app/workers/calendar_sync.py`) stores every event it reads itself, started or not, with `_ingest_calendar_event(..., queue_evaluation=False)`. This replaces `ingest_calendar_event.delay`, and `store_now` goes away.
- A cancelled event is also applied in the scan (`_cancel_calendar_event`), before the sweep. Then the sweep never drafts an event that the same read says is cancelled.
- The scan's sweep (`evaluate_due_events`, then the name rule's picks) runs the rules once, so `entries_created` counts entries made from events the scan has just read.
- If storing or cancelling one event fails, it falls back to the queue as today (`.delay`). The log carries the event id and error class, never its text. A queued fallback may still check rules on its own; that is rare and safe.
- Backfill already works this way and is unchanged.

**Cost.** A scan holds its worker slot a little longer on a big first read (90 days back and forward). Each ingest takes a few milliseconds, and the scan lock has a 30-minute limit kept alive by a heartbeat. The build times a scan of 300 events on the dev stack and records the result in the PR.

## Approaches

- **Row 31:** (a) store in the scan, as above, chosen: it is what backfill already does and the row asks for it. (b) Keep the queue and have the panel count later by polling the queued jobs. Rejected: more moving parts, and the count would still change after the scan "finished".
- **Row 77, scripts without spaces:** (a) match anywhere when the whole value is in such a script, chosen. (b) A word-segmentation library. Rejected: a new dependency on the NUC for a rare case, and names are often not in its dictionary.
- **Row 77, marks in Python:** checking the characters around each match by hand (`unicodedata`), chosen over adding the `regex` package for `\p{M}`, which is not in the lock file.

## Weighed against the core goal

- **Less work for the parent (point 1):** more of the right events become entries with no rule-writing. The panel's number is honest.
- **True (point 4):** fewer false matches ("मीर" no longer matches "मीरी"). The one new loose case is a Han, kana or Thai name inside a longer name.
- **Privacy:** no change. Logs carry event ids and error classes only, as row 78 requires.

## Verification

- **Row 77 unit tests:**
  - "O'Neil" and "O’Neil" match each other both ways, for `contains_word` and `equals`.
  - "मीरा" keeps its last sign, matches "मीरा" and not "मीरी", and "मी" makes a rule.
  - "李明" matches inside a Chinese sentence, and "さくら" inside a Japanese one.
  - "Ann" still doesn't match "Planning".
  - The web's `nameRuleWord` gives the same word as the server for these names.
- **Row 31 integration tests:**
  - A scan that reads an ended matching event reports `entries_created == 1`, and nothing goes to the queue.
  - A future event is stored by the scan.
  - A cancelled event in the same read is never drafted.
  - A failed store falls back to the queue.
  - The name rule's thirty-match first scan still drafts the newest five.
- **Checks:** the full test run, then the dev-stack check.
- **After the deploy:** on the live site, a scan's count matches the entries it made (checked in the database, counts only).

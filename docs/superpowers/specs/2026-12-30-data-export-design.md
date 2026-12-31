# Download my data (row 159)

Status: **approved by Andrew, 2026-12-30.** First release live since 2026-12-30 (#371); the second, "Open this.html", is built and not live yet. "Andrew" marks what he decided; "call" marks what Claude filled in.

## Why

Andrew, 2026-12-30: "I want to do a more comprehensive user data download feature. So users can take their data and export it." It replaces "Download a whole diary", and it is the export that `design/08-security-privacy.md` (§ GDPR/CCPA posture) asks for before the app goes public.

On the live site on 2026-12-30: 203 photos, 394 MB, 193 of them in one account; the longest diary has 27 entries.

**Against the goal (`design/00-vision.md`):** nobody has to do anything with it, so the diary stays barely touched. Being able to leave with everything is part of being trusted with a child's life, and helps the second goal, bringing other parents in.

## Goals, and what it is not

- A person gets everything that is theirs, in files that other programs can read and that they can read themselves, without asking us.
- **Not** a way back in: there is no import. **Not** the nightly backup. **Not** the PDF of `COMPETITION.md` X-1.
- **It would be a failure if** it showed somebody an entry they can't open, gave away where or when another person's photo was taken, looked whole while something was missing, or slowed the app for others.

## Approaches

- **Made while it downloads (Andrew's choice, "for now").** Starts at once, and no copy stays on the server. A download that breaks off starts over, so it comes in several files.
- **Prepared in the background, with a queue.** One file that can be resumed, but a copy of the family's photos stays on the server for days, and people wait. Andrew: "If it bogs down our services then we can revisit and do B + a queueing system." See *When to change to the queue*.
- **Put together in the browser.** Dropped: a phone runs out of memory.

## The page

`/export`, "Download my data":

```
Download my data

What to include
[x] Emma's diary        27 entries, 180 photos
[x] Your other photos   13 photos, not in a diary of yours
[x] Drafts and "Just for us" entries
[x] Your account        profile, settings, friends and family

Data for other programs    [x] JSON   [ ] CSV

Your files
Perfect Day data.zip                 small    [Download]
Emma's diary 2025.zip               210 MB    [Download]
Emma's diary 2026.zip               180 MB    [Download]
Your other photos.zip                25 MB    [Download]

These files hold your photos and private entries.
Keep them somewhere safe.
```

- **Everything starts ticked, with JSON** (call). Somebody in a hurry only presses Download.
- **JSON, CSV or both** (Andrew). With neither ticked there is no data file.
- **One file for each diary, by year when it is over 500 MB**, and a year over 500 MB in parts, cut between entries (call). Each opens by itself. The sizes are close, not exact.
- A browser doesn't tell a page when a file has arrived. After a press the row says "Started. Look in your browser's downloads."
- One download at a time for each person, as on the Photos page.

## Where to find it

1. **Profile**, a section "Download my data" above "Delete account" (Andrew).
2. **Delete account** (Andrew): "Want a copy first? Download my data", above the box where they type DELETE.
3. **Signing in during the 7 days** (Andrew): the screen that offers "Restore my account" also has "Download my data". It doesn't cancel the deletion, and the page keeps saying on which day the account goes. Today that screen takes the place of every page, so `/export` becomes the one exception.
4. **The email about the deletion** gets a line: "You can still download your data until then. Sign in to do it" (call).
5. **Before agreeing to changed terms** (call). Somebody who won't agree can already delete their account; they should be able to take their data first.

An account that was deleted in the admin panel can't sign in, so it can't export either. They would have to write to us.

On every plan (call): a family's own data is never behind a plan.

## What is in it

**Whose things (Andrew: A).** Everything in the diaries they own. From diaries shared with them, only their own photos and comments.

| From | In it |
|---|---|
| Account | name, email, plan, settings, notice choices, special days, when they agreed to which terms; friends' names; their profile picture |
| Each diary they own | its settings, the child's name and birth date among them; its rules; who it is shared with, by name and role |
| Each entry in it | dates, title, text, status, who wrote it, place, weather, who is tagged, the calendar events behind it (title, time, place, notes) |
| Comments and reactions | on those entries, with the writer's name; a GIF as its web address |
| Wish lists and invitations | the lists, gifts and who claimed them; the invitations, answers and head counts |
| Their own photos | the original files, with the date and place the camera wrote in them; both are in the data as well |
| Other people's photos in their diaries | clean copies, without place, camera or time (Andrew), as Save gives today. The data doesn't have the time or place either; the file is named after the entry's day |
| Diaries shared with them | their own photos, and their own comments with the day of the entry |

**Left out, and the page says so:**
- What is in "Recently deleted". It has to be restored first.
- Their comments on entries they can't open any more. A comment there would show that the entry still exists.
- Other people's email addresses, and the guests of calendar events.
- What guests wrote about food and allergies. We promise to delete that 30 days after a party; a download would keep it for good (call).
- Their gift claims, answers and tags in other people's diaries (call; easy to add).
- Passwords, sign-in and Google keys, links to shared pages, and our own records of AI calls and scans.

## The files

```
Perfect Day data.zip             Emma's diary 2026.zip
  Read me.txt                      Open this.html
  data.json                        photos/2026-12-14 12.00.05 a1b2c3d4.jpg
  csv/entries.csv
  csv/comments.csv
  csv/photos.csv
  csv/…
```

- **JSON is the complete one:** one file, with a version number, and times in UTC with the diary's time zone.
- **CSV can't hold lists inside lists**, so it is one file for each kind of thing, joined by `id`. It has a mark so that Excel shows accents properly. A cell that starts with `=`, `+`, `-` or `@` gets a `'` in front, because Excel would otherwise run it as a formula, and comments are written by other people. "Read me.txt" says so; JSON has the text untouched.
- **"Open this.html"**, the diary to read: the entries by date with their text, photos, weather and comments, drafts and "Just for us" entries marked as such. It works without internet and asks nothing from any website. It has no scripts, and what people typed is shown as text only.
- Every diary with an entry has a file, also one without photos (call, second release), so that there is always a page to read.
- The page shows the photos in the zip. For a HEIC photo, which most browsers can't show, it uses the JPEG we already keep, next to the original. Nothing is resized for it, so it costs the server little.
- A photo has the same file name in the data and in the zips. A photo that couldn't be read is named in "Photos left out.txt", as today.
- **Phones (unproven):** the zip downloads on a phone, but I don't know whether a phone shows the photos when "Open this.html" is opened from it. We try it on both. If not, the page says "Best opened on a computer".

## Keeping it safe

- It uses the way of row 156: a ticket that works once, for five minutes, sent in a form and never in an address, and ended by "Sign out of all devices".
- **An email after the first download of a day** (call), if the address is confirmed: "A copy of your Perfect Day data was downloaded. If this wasn't you, sign out of all devices and change your password." Nothing from the diary is in it.
- **Signing in again before a download** (Andrew, 2026-12-30: yes, before the release): with the password, or with Google for somebody who has none. It lasts 15 minutes, for the page that asked, so several files need it once; a reload asks again. Google doesn't stand in for a password that exists, because a computer is often signed in to Google. Ten tries in ten minutes. It helps against somebody who picks up a signed-in device, not against somebody who can also use its saved passwords or its Google account.
- `audit_log` gets a row with the time, not what was chosen. Logs get counts only.

## Not slowing the app down

- One photo at a time in memory, and no database connection held while sending, as today.
- **At most two of these downloads at once for everybody together** (call). A third person reads "Others are downloading right now. Try again in a few minutes."
- Each download logs how long it took and how large it was.

**When to change to the queue** (call), any of these:
- other people's requests get more than twice as slow while a download runs;
- the API uses over 150 MB more memory during one;
- people are told to wait more than a few times a week.

## Promise to families

**Touched, a little.** Nothing goes to a third party. New is that a diary's owner can take everybody's photos and comments in it at once; one by one they could already. `/privacy` says so in the same release, and says how to get a copy of your data. Nobody is asked to agree again (call): what each person can see doesn't change.

## Two releases

1. The page in all its places, the data as JSON and CSV, the photos, the email, `/privacy`.
2. "Open this.html".

## How we check it

- **Who gets what:** test accounts as owner, editor, viewer and tagged friend. Each file is compared with what that person can open in the app. A "Just for us" entry leaves no trace in a viewer's files.
- **Nothing forgotten:** a test lists every table and column and fails until a new one is put under "in it" or "left out".
- **Other people's photos:** no place, camera or time in the file, the data or the file name.
- **CSV:** opened in a spreadsheet program, with accents, line breaks and a comment that starts with `=`.
- **The page:** opened with the network off, with no request to any website, and with `<script>` typed in a comment.
- **Closing an account:** delete, sign in, download, and the account is still going on the same day. Refused after the deadline and for an account deleted in the admin panel.
- **Size:** a test diary of 2,000 photos: each part opens, and a download that breaks off never looks whole.
- **The live server:** memory, and how fast other requests are, during two downloads at once, against the limits above.
- **Andrew:** the download on his iPhone, an Android phone and his computer.

## For the builder

- Reuse `services/photo_download.py` (ticket, turn, `zip_parts`), `make_save_copy`, `lib/postForFile.ts` and `services/entry_access.py`. The ticket names what to export (a diary and its dates, and the choices), not photo ids, and `use_ticket` must let an account in its 7 days through, but only for this.
- Routes use `get_current_user_within_grace`. `AuthProvider` lets `/export` past the restore screen and the agreement. `test_agreement_routes.py` and `test_entry_reads_go_through_the_rule.py` name the new code.
- A zip stays far under 4 GB, so `_Pipe` needs no change for size.

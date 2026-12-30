# Photo manager, step two (row 156)

Status: **approved by Andrew, 2026-12-30.** Both releases live 2026-12-30 (#363, #364); saving to Photos works on a real iPhone (Andrew, 2026-12-30). "Andrew" marks what he decided; "call" marks what Claude filled in. Step one: `2026-12-29-photo-manager-design.md`.

## Why

Andrew: "Make it a more fully featured photo management tool. Since that is the one place a user can manage photos for their entire account." Step one was the everyday part. This is the tidying: finding what is loose or undated, putting a wrong date right, and getting photos back out.

On the live site on 2026-12-30, everybody together: 199 photos, 385 MB, 22 on no entry, 11 without a date.

**Against the goal (`design/00-vision.md`):** the diary stays barely touched; nothing here has to be done. Getting your own photos out again is part of trusting us with them.

## The page

```
Recently deleted
Go to [December 2026 v]                 [Select]
All · Not on an entry (22) · No date (11)
```

- **Filters:** one at a time, only shown when there is something in them. "Go to", "Select all" and the ticks work within what is shown. Ticks on photos that a filter hides are dropped, so that nothing is deleted unseen (call).
- **"Not on an entry"** means on no entry at all. A photo on an entry this person can no longer open (they left the diary) isn't listed there: deleting it would take it off that entry (call).

## Details, in full screen

- The date and time, the size of the file, and the entries it is on, as links: title, day and diary. Only entries this person can open. **Changed while building:** the design said "Also on an entry you can't open" if there are others, but that would tell a viewer about a "Just for us" entry, which step one never does. With no entry to show it always says "Not on an entry you can open."
- **Change date**, there and for ticked photos.
- Only in your own library, not when a photo is opened from an entry.

## Changing a date

- **One photo:** a day, and a time if you want. **Several:** one day for all; each keeps its time of day, and one without a time gets noon (call).
- It moves the photo to that day in the library, and changes its place among the photos of its entries, in shared diaries too. It never moves an entry, and nothing is sent to the AI.
- **"Use the photo's own date"** puts back what the camera said. We keep that date; the file itself is never changed (call).
- Not after tomorrow, not before 1826, the year of the first photograph (call).
- Not now: moving many photos by the same number of hours, for a camera whose clock was wrong. Say so if you need it (call).

## Downloading

- **Andrew: the original files**, with the date and place the camera wrote in them. The page says so before it starts: "These are your original files. Many say where and when they were taken." Save in full screen stays a clean copy.
- Ticked photos, up to 200 at once, as one zip file. Names from the date: `2026-12-14 12.00.05.jpg`; a date changed here is in the name, not in the file (call).
- An iPhone keeps HEIC files as they are; some computers need an extra program to open them.
- **iPhone (call, unproven):** a zip lands in Files, not in Photos. Up to 20 photos at once go through the share sheet, whose "Save Images" puts them in Photos. Needs a try on a real iPhone; if it doesn't work, the zip is what remains.
- On every plan: they are your photos.

## Large libraries

- A tick redraws only the days it changes. Goal: under 0.15 s with 1,000 photos on a processor slowed 6 times (0.3 s before). Measured 2026-12-30: about 0.02 s, and 0.1 s with 5,000.
- Ctrl+P prints up to 100 photos from the month on screen, not the whole library (call).

## Left out

- **"Largest first"** (Claude's advice): it helps somebody who runs out of room, and nobody is near it. The Free plan has 1 GB; the whole site uses 385 MB.
- Searching by place: few photos have one.

## Promise to families

**Not touched.** Nothing new leaves Perfect Day; a download goes to the person whose photos they are.

## For the builder

- Two releases (call): first filters, details, dates and speed; then downloading, which waits for the iPhone.
- `LibraryPhotoOut` gets whether the photo is on any live entry, beside the count of those the person can open.
- Migration: keep the camera's date beside `photos.taken_at`, which stays the date everything uses. Additive.
- Changing dates: own, live photos only, 200 at most, all or none; days and times are read in the person's zone, as `photo_zone` does.
- As built: not a link but a form with the secret inside, so it is in no address at all.
- Download: a link that works once, for 5 minutes, made after the usual sign-in check; the address must not reach a log. The server decrypts and sends one photo at a time, without compressing and without writing to disk; one download per person at a time. It must not hold a database connection while it sends.
- A photo that can't be read is left out and named in a text file in the zip, not silently missing.

## Verify

- Server: somebody else's photo can't be dated or downloaded; the link works once and not after 5 minutes; the camera's date comes back; order on an entry follows.
- Web: ticks and filters together; dates across a time zone and at midnight; the measured tick.
- On the NUC: memory while 200 photos download, and that pages still answer.
- Live with two test accounts, at phone and desktop size. Andrew: an iPhone.

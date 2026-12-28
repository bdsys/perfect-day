# Perfect Day — the core goal

Weigh every design decision against this page. A change that doesn't move Perfect Day closer to the goal below has to justify itself some other way, and a change that works against it needs Andrew's explicit OK. Andrew has other goals too; they're added here as he names them (the second: [bring other parents onto Perfect Day](#a-second-goal-bring-other-parents-onto-perfect-day)).

## The goal, in Andrew's words (2026-11-20, typos fixed)

> I wanted an automated online diary that I didn't have to touch very much. It would pull from my calendar, AI would write about it and automatically put in photos from that day that match me and my daughter. […] I just wanted a way for my wife and my mom to see the things me and my daughter do online without using Facebook and without me having to put a ton of effort and time into it.

> Like Facebook but not out in the open since it's kids. More private and intentful.

## What that means

1. **Almost no effort from the parent who keeps the diary.** The app finds what happened (calendar, photos, weather), writes it up, and gets it to the family. Every step the parent has to take is a cost. Prefer a sensible hidden default to a setting, and a setting to a chore (see also the "magic" principle: busy parents need it to just work).
2. **The family sees it.** The diary is written to be read by a few chosen people: today, Andrew's wife and mom. An entry nobody sees has only done half its job. They read; helping write is a maybe.
3. **Private and deliberate.** Only people the parent invited can see anything, never "anyone with the link", never public, because it's a child's life. Nothing private travels by email: emails carry a link, not photos or entry text. Coordinates go to the owner only.
   - **Exception: link-only pages for people outside the diary** (Andrew, 2026-11-23). An invitation, a shared wish list and a "send me photos" page open for anyone holding their link, because parents from school or daycare need to RSVP, see the details and the wish list, or send photos, without signing up. They stay private in every other way:
     - They show only what the parent put on that page. Never diary entries, diary photos (except the ones a parent chose to send, below), the diary's places, or other guests' names, answers or photos.
     - The link is long and unguessable, never listed anywhere, and search engines are told not to index it.
     - The parent can turn a link off at any time, and every link stops working a week after its date (a request for photos, or sent photos: a week after it was made).
     - Guests' photos go only to the parent, who decides whether any of them enter the private diary.
     - What guests tell the parent about their children (allergies, food needs) is deleted from Perfect Day 30 days after the event; the nightly backups that still hold it expire within about 4 months.
     - Design: `docs/superpowers/specs/2026-11-23-invitations-and-wish-lists-design.md`.
   - **Sent photos** (Andrew, 2026-12-04, tracker row 72). The owner or an editor sends up to 20 of an entry's photos to one other parent through a link. Unlike the pages above, it asks for a sign-in first ("We keep children's photos private"):
     - Before signing in, the link shows only who sent how many photos. No picture, entry, diary or place.
     - The first account to sign in gets its own copy, re-made without location or camera data. After that the link works for nobody else.
     - It stops after a week, when the sender turns it off, or when the entry is deleted or the sender can no longer edit the diary.
     - Design: `docs/superpowers/specs/2026-12-04-send-photos-design.md`.
   - **Tagged friends** (Andrew, 2026-12-28, tracker row 148). A friend tagged in an entry sees that one entry without being in the diary:
     - The entry with its photos and all its comments, also those from before the tag. Never another entry, the diary's name or the child's age.
     - Only while the entry is published for everyone in the diary. A draft or a "Just for us" entry opens to nobody by a tag.
     - Only by a deliberate pick on the "With" line or from the list that typing @ opens. The text itself opens nothing.
     - Everyone who can read the entry sees who is tagged, and the owner hears when an editor tags somebody from outside. Taking the tag off, or removing the friend, closes it.
     - Design: `docs/superpowers/specs/2026-12-28-tagging-design.md`.
4. **True.** The AI writes only from facts in the source data, never invented feelings or details. The family is trusting what they read.

## A second goal: bring other parents onto Perfect Day

Andrew's words (2026-12-04, while designing "Send photos", typos fixed):

> We should make an attempt to keep them in our ecosystem by having it live in their account. […] We build those kind of features now and make them power the platform for other use cases we have.

On signing in before seeing sent photos:

> It adds a layer of security, which we can even spell out as the driving factor: to see this picture you'll need to authenticate, because we take privacy seriously.

What that means: when Perfect Day hands something to a parent outside the diary, it should land in their own account, not only in a link, without weakening point 3. Build these pieces generally (a share, a link, an expiry) so later uses can sit on them: a party's guests, and venues booking parties (tracker row 85, an idea).

## Where it stands (2026-11-23)

- **Calendar → AI entry:** works.
- **Photos from that day, automatically:** blocked on the web. Google closed automatic library access on 2025-03-31. The remaining route is the phone app reading the camera roll (`design/11-mobile-app.md` M-1). Today photos are added by hand.
- **Getting it to the family:** sharing is built and deployed (2026-11-23, PR #93): family see the diary by invitation, as viewers or, on Family, editors. Still to come: email and phone notifications (with email verification), a per-rule choice of how entries get shared, and a co-parent's calendar feeding the diary.

## How to use this page

When weighing a choice, ask:

- Does it reduce or add work for the parent who keeps the diary?
- Does it help the family actually see the entries?
- Does it keep the diary private to the people invited?
- Does it keep what the family reads true to the source data?

Say in the design which of these a choice serves or costs.

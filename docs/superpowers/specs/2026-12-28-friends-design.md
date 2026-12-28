# Friends: link Perfect Day users (row 147)

Status: **approved by Andrew, 2026-12-28.** "Andrew" marks what he decided on 2026-12-28. "Call" marks what Claude filled in; he can change any of them.

## Why

Andrew: "add the ability to add 'friends and family' so we can link PD users together […] The benefit of adding eachother like this is the ability to tag eachother and easily share photos, diaries, wishlists and events."

Today every share starts from nothing: type an email address for a diary, or make a link and send it yourself for photos, wish lists and invitations, each time again, also for the same person.

**Against the goal (`design/00-vision.md`):** serves point 1 (less work for the parent) and the second goal (other parents on Perfect Day). Point 3 holds: being friends opens nothing by itself.

## Goals

1. Two people become friends once, both agreeing; after that each picks the other by name.
2. **Being friends shares nothing by itself** (Andrew). It never opens a diary, an entry or a photo.
3. **No public search for people** (Andrew). Nobody can find out who is on Perfect Day.
4. **People already in your diaries become friends with you automatically** (Andrew): the diary's owner and each person in it, not those people with each other.

**Not in this:** tagging (row 148, which builds on it), messages between friends, friend suggestions, friends of friends, and a different list for family and for friends (call: one list, called "Friends and family").

## What people see

**Profile → Friends and family**

    Friends and family
    Pick them by name when you share a diary, photos, a wish list or an
    invitation. They see nothing of yours until you share it.

    (K) Kate            In Emma's Diary          Remove
    (S) Sam                                      Remove

    [ Add someone ]

    Waiting: link made Dec 28, works until Jan 4   Copy   Turn off

- **Add someone** makes a link to send by text. It works for one person, for 7 days (Andrew saw this and had no objection).
- **Opening the link:** sign in or sign up first. Then: your name and picture, "Kate wants to add you on Perfect Day. You each see the other's name and picture, nothing else." and **Accept** or **Not now**.
- **You're told** in the bell when someone accepts.
- **Remove:** they aren't told. **Changed by Andrew after release 1 (2026-12-28):** "If you remove a friend it should remove all of their access to read anything you've shared with them by default", with an opt-out. The question says they won't be able to open Emma's Diary any more, and a box lets them keep it.

**Sharing by name.** The first friend you pick is one tap; the old ways stay for everybody else.

| What | Today | With a friend |
|---|---|---|
| A diary | Type an email, send the link, they accept | Pick the name and viewer or editor. They're in at once, and the bell tells them. They can leave at any time (call) |
| An entry's photos | Make a link, send it | Pick the name. The photos land in their photo inbox |
| A wish list or an invitation | Send the page's link | Pick names. The bell tells them and opens the page |

## Rules

- **Plan limits:** a friend with a diary counts toward its people limit, as now. Having friends doesn't count and is on every plan.
- **Automatic friends:** made when someone accepts a diary invite, and once for everybody who is in a diary at the release. When a diary changes hands, the new owner and its people become friends too (call).
- **Friends and diaries are separate afterwards** (call): leaving or being removed from a diary doesn't end the friendship, and removing a friend doesn't end diary access (**the second half changed on 2026-12-28**, see Remove above). A removed friend isn't added again by itself; only a new diary invite or friend link does that.
- **Names:** making or accepting a link needs a display name, as sharing does (row 125). A friend's email address is never shown, except where you typed it yourself (the Sharing page's rule).
- **Pictures:** friends see each other's profile picture. So does somebody who opened your link and signed in.
- **Too many:** at most 200 friends and 20 open links per person (call).
- **A deleted account** leaves everybody's list at once, comes back if it is restored, and its friendships are erased with it.

## Approaches

- **A stored friendship per pair (picked).** One row per two people, made by a link or a diary invite. It outlasts a diary, can be removed by itself, and gives tagging one thing to check.
- **Work it out from shared diaries, and store only the others.** Nothing to fill in at the release, but you couldn't remove a friend who is in your diary, and friends would vanish when a diary is deleted.
- **A one-way contact list.** Simplest, but the other person never agreed, and tagging needs that they did.

## For the builder

- **`friendships`:** `id`, `user_a_id`, `user_b_id` (both cascade; a check that a < b; unique pair), `created_at`. All reads and writes go through `services/friends.py`: `are_friends`, `friends_of`, `make_friends` (repeatable, no error when they already are), `unfriend`.
- **`friend_links`:** `id`, `user_id`, `token_hash`, `token_encrypted`, `expires_at`, `accepted_at`, `accepted_by_user_id`, `revoked_at`. Not `public_links`: that table needs a diary. The address is `/s/friend-{token}`, so everything that already keeps `/s/` links secret covers it (`design/08-security-privacy.md` § Tokens in logs); the API takes the token in the request body.
- **Accepting** locks the link's row, so two people can't both use it. Your own link says so and stays open. An unknown, used, expired or turned-off link gives one same answer.
- **`friend_sends`:** `from`, `to`, `kind` (`wish_list`, `party`), `target_id`, `created_at`, for the bell. The page's link is looked up when the bell is read, so a turned-off page is no longer offered.
- **Every "pick a friend" endpoint** checks on the server that they are friends now, and answers 404 when they aren't.
- **Restoring a backup** must not bring back a removed friend or a turned-off link: both become kinds in `services/taken_back.py`.
- **Never** in an AI prompt, a log line, telemetry, an email or the admin panel's lists.
- **Pages:** `/privacy` gets a short part, "Friends", in the same release. No new company gets data and the AI gets nothing, so nobody is asked to agree again. **Promise to families: touched only in that who sees your name and picture grows, by your own choice.**

## Two releases

1. Friends, the link, the automatic ones, and sharing a diary by name.
2. Photos, wish lists and invitations by name.

Tagging (row 148) needs only the first.

## Verify

- Two accounts: link, accept, both lists show the other; the link then fails for a third account, and with the same answer as a made-up link.
- After the migration on a copy of the database: the number of friendships equals the number of different owner and member pairs.
- A friend can open no diary, entry or photo that wasn't shared (a test over every read endpoint).
- Remove a friend, restore last night's backup in the drill: still removed.
- `make test-all`, the dev stack check, then on the live site with two test accounts.

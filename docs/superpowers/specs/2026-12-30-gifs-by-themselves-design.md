# GIFs show by themselves (row 158)

Status: **approach A chosen by Andrew, 2026-12-30.** "Andrew" marks what he decided; "call" marks what Claude filled in. Builds on `2026-12-28-gif-comments-design.md`, whose tap it replaces.

## Why

Andrew: "make it so GIFs show by default instead of hide." A GIF behind a button is a joke you have to ask for.

**Against the goal (`design/00-vision.md`):** less to do to enjoy an entry. It costs a little of point 3 (private): KLIPY learns the internet address and browser of everybody who scrolls to a GIF, not only of those who tap.

## Approaches

| | Trade-off |
|---|---|
| **A. By themselves, one switch in Profile, on (chosen, Andrew)** | Keeps the promise; most people never touch it |
| B. By themselves, no switch | Least to build; breaks "a new third party receiving families' data ships with a way to turn it off" |
| C. Each person's first tap turns them on for good | Most private; not what he asked for |

Loading them through our server, so that KLIPY sees nobody, is against its rules without written approval.

## What it does

- A GIF in a comment loads and plays when it is within 400 px of the screen. "Hide GIF" stays under it; a hidden one stays hidden until tapped or the page is loaded again (call).
- **Profile § GIFs: "Show GIFs automatically"**, on for everybody, also for accounts from before. Off: the "Show GIF" button, as before. Saved with the account, so it holds on every device.
- **Reduce motion** on the device: the button, whatever the switch says (call).
- **The line under comments with a GIF** says what happens: "GIFs come from KLIPY, which sees your internet address. You can turn them off in Profile." With the button it stays "… when you tap Show GIF."
- Gone, or KLIPY down: as before, with the button to try again.
- **Fails towards the button (call):** the web app shows GIFs by themselves only when the server says the switch is on. An older server, or an account not loaded yet, means the button.
- Searching is unchanged: nothing is asked of KLIPY until something is searched for.

## Promise to families

**Touched:** more people's internet address and browser go to KLIPY. Nothing from a diary does. `/privacy` and `/ai` say so in the same release, and name the switch. **Asking everybody to agree again (row 133): no (Andrew, 2026-12-30: "We don't need to ask people to agree again").** KLIPY is on both pages already, and the switch is there from the start. He was told the other side: the rule's own example is "a new company receiving their data", and this reaches people who never chose it.

## For the builder

- Migration 0084: `users.show_gifs` boolean NOT NULL DEFAULT true. Additive: the release before ignores it.
- `GET` and `PATCH /v1/auth/me`: `show_gifs`, not null.
- Known, as for the other Profile switches: going back to a backup also takes the switch back to that night.

## Verify

- Server: on by default, changes alone, refuses null.
- Web: by itself only near the screen, only with the switch on and without reduce motion; nothing asked twice; hide stays hidden; failure gives the button.
- Browser test with KLIPY replaced: Maya's GIF shows without a tap; one far down the page isn't asked for until she scrolls; with the switch off nothing is asked until she taps.
- `make test-all`, the dev stack check, then the live site with two test accounts.

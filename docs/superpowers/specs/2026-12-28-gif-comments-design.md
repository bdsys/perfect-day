# GIFs in comments (row 149)

Status: **way chosen by Andrew on 2026-12-28 (KLIPY); this design waits for his approval.** Nothing is built. "Andrew" marks what he decided; "call" marks what Claude filled in.

## Why

Andrew: "Add the ability to comment a GIF on an entry." And: "No the GIFs doesn't need an off switch. It's just pulling in silly gifs. We aren't sending user data anywhere." Asked again once the companies' rules were known: "Is there anyway to use giphy or klipy? Otherwise I'm OK with B", then "use klipy".

**Against the goal (`design/00-vision.md`):** it makes answering an entry more fun for the family. It costs a little of point 3 (private): whoever searches for a GIF or taps one connects to KLIPY.

## Approaches

| | What the family gets | What leaves Perfect Day | Why not |
|---|---|---|---|
| **KLIPY from the browser, each GIF behind a tap (chosen)** | Search millions of GIFs | Whoever searches or taps: internet address, browser, which GIF, when | |
| Our server fetches from KLIPY | The same | Search words, not who | Needs KLIPY's written approval first |
| GIPHY | The same | As KLIPY | Price by email; its API terms could not be opened (403) |
| Our own set of animated emoji (B) | A few hundred, no real GIFs | Nothing | The fallback if KLIPY doesn't work out |

GIPHY forbids going through our server at all ([best practices](https://developers.giphy.com/docs/api/best-practices/)). Tenor's API closed on June 30, 2026 ([9to5Google](https://9to5google.com/2026/06/30/google-tenor-api-gif-updates/)).

## What KLIPY says (read 2026-12-28)

- "API requests and media loads must originate from the user's mobile app, desktop app, or web browser", and "Do not store, mirror, re-host, rewrite, or retain copies of KLIPY media" ([integration requirements](https://docs.klipy.com/integration-requirements)). The same page: keep the order of the results, don't filter them ourselves, and don't change the media addresses.
- One GIF can be fetched again by its short name (slug): "Ideal for restoring saved content, displaying favorites, or loading shared links" ([Items API](https://docs.klipy.com/gifs-api/gifs-items-api)). So a comment keeps the slug, never an address or a file.
- The search box must say "Search KLIPY"; "Powered by KLIPY" is optional ([attribution](https://docs.klipy.com/attribution)).
- A test key allows 100 requests an hour; production access is asked for in the [Partner Panel](https://docs.klipy.com/getting-started).
- Ads are asked for with `ad-*` parameters ([ads](https://docs.klipy.com/advertisements/receiving-an-ad)). We send none. That none then appear is likely, but **not stated**.
- Not for anyone under 13 ([terms](https://klipy.com/support/terms-services)).

**To prove with a test key before anything else is built.** If one fails, stop and tell Andrew:

1. A web page may call the API and load the pictures (CORS is not mentioned).
2. Search works without `customer_id`, KLIPY's number for one person. We don't want to send one.
3. No ads come back.
4. A slug fetched again gives the same GIF.

The key is in each request's address, so anyone signed in can read it in their browser. Whether it can be tied to our site is not stated. The worst case is that somebody uses up our requests: GIFs stop, nothing of a family's is behind it (call: accepted).

## What it does

- **Adding (Andrew: a comment can be a GIF):** a **GIF** button beside Send opens a search box, "Search KLIPY". Nothing is asked of KLIPY until something is searched. A tap on a picture picks it; it goes with the comment, with or without words (call).
- **Reading:** the comment shows a **Show GIF** button. A tap loads that one GIF from KLIPY. It says "from KLIPY" beside it (call).
- **The first time** somebody opens the search or taps Show GIF in a browser, one line says: "GIFs come from KLIPY, which sees your internet address and what you search for." Not a question, no box (call).
- **Off switch:** none (Andrew). The tap does that for each reader: nobody connects to KLIPY without choosing it.
- **A GIF is a comment:** the same people see it, the writer or the owner deletes it, the bell says "Kate commented", the limit on how many is the same.
- **Filter:** the strictest, `content_filter=high`, on every search (call).
- **Less motion:** no special case. Nothing moves until it is tapped, and a second tap hides it (call).
- **Gone, or KLIPY down:** "This GIF can't be shown right now." The words and the rest of the page work.
- **No key set:** no GIF button, and old GIF comments say the same line. That is also how to turn it off for everybody.
- **Never** sent to the AI, an email, a log line or telemetry.
- **Not in the first release:** GIFs without a tap, favourites, trending, stickers.

## For the builder

- Migration: `entry_comments.gif_slug` text NULL. `body` may be empty only with a slug. Additive: the release before shows an empty comment.
- `POST …/comments` takes `gif_slug`: letters, digits, `-` and `_`, at most 200 characters; `CommentOut` returns it. The server never calls KLIPY.
- The key comes from the server (`KLIPY_APP_KEY` in `app.env`, added by `envfile.py ensure`) to signed-in people only, so it can be changed without a build.
- `apps/web/src/lib/klipy.ts` is the only file that knows KLIPY: search and one by slug, `referrerPolicy: 'no-referrer'`, no cookies, no `customer_id`, no share call. Small formats (webp or mp4) from the answer, addresses used as they come and never kept.
- The browser measurements (Grafana) must not record KLIPY requests: their addresses hold the search words and the key.
- Whether it is one entry or many, the search closes on Escape and works from the keyboard.

## Promise to families

**Touched:** a new company receives something, from people who search or tap. In the same release:

- `/ai` § Who else gets anything, and `/privacy` § Who receives it: "KLIPY gets what you search for when you add a GIF, and the internet address and browser of anyone who searches for a GIF or taps Show GIF. Nothing from your diary."
- `/ai` § Who can see reactions and comments says they are "never sent to the AI or to any other company". Add: "A GIF in a comment comes from KLIPY, which can tell that somebody opened it."
- **Asking everyone to agree again (row 133): no (call).** The rule names "a new company receiving their data". Here nothing goes unless a person taps, with the line above at that moment. Andrew may decide otherwise.

## Verify

- The four points above, with the test key.
- Server tests: a GIF with and without words, a wrong slug, neither words nor GIF.
- A browser test with KLIPY replaced by a stand-in: opening an entry with a GIF makes **no** request to KLIPY until Show GIF is tapped; the search sends only the words, the filter and the key.
- A test that no AI prompt, email or measurement holds a slug or a KLIPY address.
- `make test-all`, the dev stack check, then the live site with two test accounts at phone and desktop size.

## Needs from Andrew

1. Approval of this design.
2. A KLIPY account and a test key; production access before the release.

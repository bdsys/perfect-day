# Dark mode (row 73) — design

**Date:** 2026-12-03 (UTC). **Status:** Andrew asked for it to be designed and built (2026-12-02) and answered the three questions. The design was shown in chat before building. Live since 2026-12-03 05:35 UTC (PRs #109, #110); phone-checked by Andrew 2026-12-03.

"Decided" is Andrew's. "My call" is Claude's and can change.

## Why
People read the diary on phones, often in the evening. It serves point 1 of `design/00-vision.md` (nothing to set up: it matches the device) and point 2 (comfortable to read). It sends no new private data anywhere.

## Decided
- Three choices: **Match my device** (the start), **Light**, **Dark**.
- Signed in: the choice is saved to the account, so it follows the person to other devices.
- Guests have their own setting, saved in their browser.

## My calls
- **Where:** an Appearance section on Profile; the same three choices at the bottom of every `/p/…` page, including the "try again" and "no longer active" ones.
- **Guest storage:** `localStorage` key `pd-theme`, as the guest forms already use, not a cookie. The server never receives it.
- **Signed in wins.** When the account loads, its choice replaces the browser's. On a guest page the control is hidden for a signed-in visitor, whose account choice applies.
- **Signing out** keeps the browser's last choice, so the login page doesn't jump. The next person to sign in gets their own.
- **No flash:** a small inline script in the page head applies the browser's choice before the page is drawn. On a new device the first visit follows the device until the account loads.
- **If storage is blocked:** the choice works until the page is reloaded, then the device's setting applies. No error.
- **Match my device** follows a change of the device's setting while the page is open. Other tabs follow a change too.
- **Without JavaScript:** light.
- **A failed save** puts the old choice back and says so.
- **Colours:** every colour moves to a variable in `globals.css`, with one dark set. Solid fills (buttons, calendar chips) get their own variables, because one blue can't be both readable text on dark and a readable fill under white text.
- **Unchanged in both:** avatar tones, the photo viewer's dark backdrop, photos. Google's button uses `outline` in light and `filled_black` in dark.

## Approaches
| Way | Good | Bad |
|---|---|---|
| **One variable set per theme, chosen by `data-theme` on `<html>` (chosen)** | One dark block, works on old phones | Needs a little JavaScript |
| CSS `prefers-color-scheme` only | No JavaScript | No choice |
| CSS `light-dark()` | Short | Colours vanish on phones from before 2024 |

## Data
`users.theme`: text, not null, default `system`, one of `system`, `light`, `dark` (migration 0028). It works with the previous release: it has a default and nothing old reads it. `GET /v1/auth/me` returns `theme`; `PATCH /v1/auth/me` accepts it and refuses null and anything else (422).

## Anti-goals
Text that can't be read in one theme. A page that flashes white. A guest's choice leaving their browser.

## Verify
- Unit: each text and background pair in both sets is at least 4.5:1, read from `globals.css` itself; no colour is typed into a component except the ones listed above.
- Unit: the rules above (wins, sign-out, blocked storage, device change, other tab, failed save, null and wrong values).
- Browser: the toggle changes the page without a reload; it survives reload and sign-out; a dark choice is on `<html>` before first paint; a guest page has its own choice and sends none of it.
- Migration from 0027 and back; the previous release on the new schema.
- `make test-all`, then the dev-stack check; 12 CI checks; Andrew's phone check after the deploy.

## Documents
`design/02-data-model.md`, `design/03-api-surface.md`, tracker row 73.

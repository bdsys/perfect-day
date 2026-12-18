# Row 118: dark mode on the admin panel (short design)

Approved by Andrew 2026-12-17 ("Sharing, agree."). Row 96 (the admin makeover) and row 39
(the main site's look) move to Andrew's own Claude Design pass; this row changes colours
only.

## Intent
Andrew reads the admin panel (often on his phone, often at night) and wants it dark like
the main site. **Vision:** a tool for the one person who runs the app; families never see
it. **Promise to families:** not touched (no family data goes anywhere new).

## Approaches
- **Share the account's appearance setting (chosen, Andrew).** The admin panel reads
  `users.theme` (`system | light | dark`, already used by the main site). One setting,
  changed on either site.
- Own admin-only setting (cookie or new column): a second switch to keep in step; no gain.
- Follow the device only (`prefers-color-scheme`), no switch: can't force dark on a light
  phone.

## Design
- **Colours as named variables** in `admin.css` (`:root`): a light set, and a dark set
  applied by `:root[data-theme="dark"]` and by `@media (prefers-color-scheme: dark)` on
  `:root:not([data-theme="light"])`. `color-scheme` follows, so form controls and
  scrollbars match. Every hard-coded colour in the file moves to a variable: text, muted,
  borders, cards, ok/warning/problem, the Logs severities (row tint and the word), the
  selected/new outline, the side panel and its raw block.
- **Server-rendered, no flash:** `page()` puts the signed-in admin's theme on `<html>`
  (`data-theme="light|dark"`, nothing for `system`). Signed out (sign-in, re-auth) shows
  follow the device.
- **The switch:** in the header, a form of three buttons (System / Light / Dark, the
  current one `aria-pressed="true"`) posting to `POST /theme` with the CSRF token, then
  back to the page it came from (`safe_next`). No script, so the CSP stays
  `default-src 'self'`. Not audited: it is the admin's own preference, not an action on
  anyone's data.
- **The main site** already applies the account's theme on load (`auth-context.tsx`), so
  a change on the admin panel shows there on its next load, and the other way round.
- Dark colours reuse the main site's dark palette where one exists (`globals.css`).

## Non-goals
Layout, fonts, spacing, navigation: Andrew's Claude Design pass (rows 96, 39).

## Checks
- Tests: theme attribute per setting; switch saves and redirects; bad value 400 (no save);
  CSRF missing 403; signed-out pages carry no attribute; `admin.css` holds no hex/rgb
  colour outside the variable blocks.
- By eye on the dev stack: every admin page in both themes, phone and desktop widths;
  `system` follows the device; switching on the admin panel changes the main site on
  its next load.

# The public home page

`/` for anyone who is not signed in (tracker row 35). Static: no sign-in, API or database code, and a test in `__tests__/` fails if anything here imports from the rest of the app.

## Moving it to a Cloudflare Worker (tracker row 137)

1. Make a small Next.js project the way Cloudflare's guide says at the time: <https://developers.cloudflare.com/workers/framework-guides/web-apps/nextjs/>.
2. Copy this folder. Show the page with the app's address: `<HomePage appUrl="https://app.<domain>" />`.
3. Copy the colours (`:root` and `:root[data-theme='dark']` in `app/globals.css`), the theme script (`lib/themeScript.ts`) and the footer's links. Without them the page is light only.
4. Move `/ai`, `/privacy`, `/terms` and `/plans` too: this page links to them on its own site, and Google wants the privacy policy on the home page's domain.
5. The app's sign-in and sign-up pages use `Rainbow.tsx` from here and link to `/` (`components/BrandLink.tsx`): keep the drawing in the app, and point that link at the new site.
6. In the app, `/` keeps only what `components/HomeGate.tsx` does for signed-in people, and sends everyone else to the new site.

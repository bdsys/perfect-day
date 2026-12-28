# Google production project (tracker row 35)

Written 2026-12-14 from Google's own pages, linked under each step. **Decision (Andrew, 2026-12-14): option B.** Production moves to a new Google Cloud project of its own, and that project is published (**In production**) without Google's verification for now. The old project (`perfect-day-dev-514922`) stays in **Testing** and serves only localhost.

**Why:** in Testing, Google ends the Calendar and Photos connection 7 days after consent. Production showed it on 2026-12-13: the first token refresh after the 7-day mark got `invalid_grant`, and scans had no Calendar for 4.7 hours until Andrew reconnected (row 35 has the log evidence). A weekly reconnect is not the barely-touched diary in [`design/00-vision.md`](../design/00-vision.md). Publishing a project of its own also follows Google's rule that testing and production use separate projects.

**Who does what.** Andrew does the steps in Google's console (Stage 1, steps 1–7). On the NUC (step 8), Claude asks Andrew before each `sudo` step, or Andrew runs them. Never paste the client's JSON file or its secret into a chat.

**Status (2026-12-23): steps 1–9 are done. Production runs on the new project** (`perfect-day-518620`), and Andrew has reconnected Calendar and Photos. Results: [step 10](#10-check-that-it-worked-claude-read-only). **Next:** the 8-day check, on or after **Thursday 2026-12-31, 2 pm Pacific**. Keep the old client until it passes. What stood in the way: [the privacy policy](#roadblock-the-privacy-policy-2026-12-23) and [the verification notice](#not-a-roadblock-the-verification-notice-2026-12-23).

## Roadblock: the privacy policy (2026-12-23)

- **What happened:** at step 7, Google's console would not let Andrew take the new project out of Testing without a privacy policy link: "Provide users a link to your public privacy policy". The site had no such page. This plan had expected that it might (step 7).
- **What Google's pages say:** the home page, privacy policy and terms links "are required for all external production apps" (<https://support.google.com/cloud/answer/15549049>, App Domain). The console asked Andrew only for the privacy policy. The policy has to say what is accessed, used, shared and protected, and how long data is kept and how it is deleted (<https://support.google.com/cloud/answer/13806988>).
- **Why not link to `/ai`:** that page doesn't say how long data is kept or what deleting does.
- **Fix:** a public page at `https://perfectday.andrewlass.com/privacy`, text approved by Andrew 2026-12-23 ([PR #266](https://github.com/bdsys/perfect-day/pull/266)). It is linked from the footer, sign-in and sign-up, and it and `/ai` link to each other. Terms of service at `/terms` ship in the same PR, in case Google asks for that link next (Andrew, 2026-12-23).
- **To get past it:** put its address in Branding (step 3), with the terms' address `https://perfectday.andrewlass.com/terms`, save, and try **Publish app** again (step 7).
- **Keep it true:** Google holds us to what the page says, so a change to what is collected, shared, kept or deleted changes `apps/web/src/lib/privacyPage.ts` in the same release. First one due: PR #252 (trashed entries and deleted photos erased after 30 days).

## Not a roadblock: the verification notice (2026-12-23)

- **What the console says:** "Your app requires verification. When you have finished configuring your information, please submit your app for review." It stays there after publishing. **Don't submit** until Stage 2.
- **Scope groups (step 5):** `calendar.readonly` and `photospicker.mediaitems.readonly` are both **sensitive**, and neither is restricted, so there is no paid security assessment.
- **Why we can skip it for now:** apps for "a limited audience (fewer than 100 users)" "can continue using the app without going through verification" (<https://support.google.com/cloud/answer/13464323>). The warning screen and the 100-user limit stay.
- **Google's pages disagree, so we tested it:** its general page says apps with sensitive scopes "must complete Google's OAuth app verification before being granted access" (<https://support.google.com/cloud/answer/13463073>), and its Photos page asks for the review too (<https://developers.google.com/photos/overview/authorization>). Step 9 was the test: on 2026-12-23 Google granted both scopes to the unverified app, and Calendar was read. Picking a photo has not been tried on the new project yet. If Google refuses either later, use the [rollback](#rollback).
- **Logo:** none uploaded. On a published app, a logo needs verification before it shows (<https://support.google.com/cloud/answer/15549049>). One is ready for Stage 2.

## Publishing and verification are two separate things

| | **Publish** (Testing → In production) | **Verification** (Google's review) |
|---|---|---|
| Who does it | Andrew: **Publish app** on the Audience page | Google; up to 10 days for sensitive scopes |
| Calendar and Photos expire after 7 days | **No longer** | — |
| Who can connect Calendar or Photos | Any Google account, without being added as a test user | Any Google account |
| "Google hasn't verified this app" screen | **Still shown** when someone connects Calendar or Photos | Gone |
| User limit | **100 new users for the project's whole life**, never reset | Gone |

What Google says:
- **Testing expires consent:** "Authorizations by a test user will expire seven days from the time of consent. If your OAuth client requests an offline access type and receives a refresh token, that token will also expire." Sign-in alone is exempt: "If your app uses Sign in with Google to authenticate users then this exception also applies." (<https://support.google.com/cloud/answer/15549945>, "Testing")
- **Publishing ends it:** on the `invalid_grant` error, "change the publishing status to In production to avoid the refresh token expiring in 7 days" (<https://developers.google.com/google-ads/api/docs/get-started/common-errors>). "Once your app is moved to 'In Production' status, refresh tokens generally don't expire unless they are revoked or remain unused for a prolonged period (typically six months)" (<https://developers.google.com/health/setup>). Neither says that verification is needed for this.
- **The button:** "A project's publishing status is considered In production after selecting the Publish app button." (<https://support.google.com/cloud/answer/15549945>, "In Production")
- **The warning screen:** "Google will display an Unverified apps warning message if your project's OAuth clients request authorization of scopes considered sensitive or restricted before your project has completed verification for those scopes." (same page)
- **The user limit:** "The user cap limits the number of users that can grant permission to your app when requesting unapproved sensitive or restricted scopes. The user cap applies over the entire lifetime of the project, and it cannot be reset or changed." The limit is "100 new users in total, after the app presents the unverified app screen". (same page, "OAuth user cap") It counts people who connect Calendar or Photos. People who only sign in with Google never get the warning screen.
- **Small audiences may stay unverified:** "If the app is intended for a limited audience (fewer than 100 users), you and your limited number of users can continue using the app without going through verification (users will be allowed to click through "unverified app" warning screens during sign-in)." (<https://support.google.com/cloud/answer/13464323>)
- **Separate projects:** "Google's OAuth policies require separate projects for testing and production." Production clients "must not contain test environments, redirect URIs, or JavaScript origins available to only you or your development team." (<https://developers.google.com/identity/protocols/oauth2/production-readiness/policy-compliance>) The old project has the `Perfect Day local` client (localhost), which is why we don't publish that project.

**Not chosen:** Google's "Personal mode" ends the expiry and the warning without review, but "Personal mode apps are restricted exclusively to the creator's Google Account", and the choice is permanent (<https://support.google.com/cloud/answer/13464323>). Nobody but Andrew could connect a calendar.

## Stage 1: stop the weekly reconnects

### 1. Create the project (Andrew)

1. Open <https://console.cloud.google.com>, signed in with the Google account that owns `perfect-day-dev-514922`.
2. Project menu at the top → **New Project**. Name: `Perfect Day`. **Create**.
3. Select the new project in the project menu. Write its **project ID** in your password manager next to the client you will make in step 6.

### 2. Turn on the two APIs (Andrew)

**APIs & Services → Library**. Search for each and click **Enable**:
- **Google Calendar API**
- **Google Photos Picker API**. Not the "Google Picker API", which is for Google Drive.

Turn them on before step 5, because Google only lists scopes for APIs that are turned on. More detail: [`docs/google-photos-picker-setup.md`](../docs/google-photos-picker-setup.md) § 1.

### 3. Branding (Andrew)

**Google Auth platform → Branding**:
- **App name:** `Perfect Day`.
- **User support email:** the address people using the app may write to. Pick one you are happy for families to see.
- **App logo:** leave empty. Google may review a project "before its name and logo are displayed" (<https://support.google.com/cloud/answer/15549945>), and a logo is not needed yet.
- **Application home page:** `https://perfectday.andrewlass.com`.
- **Privacy policy link:** `https://perfectday.andrewlass.com/privacy`. Required: Google refused to publish without it (2026-12-23). Live since 2026-12-23.
- **Terms of service link:** `https://perfectday.andrewlass.com/terms`, live since 2026-12-23 (PR #266). Google hasn't asked for it (2026-12-23); it is there in case it does.
- **Authorized domains:** `andrewlass.com`.
- **Developer contact information:** your email.
- **Save.**

### 4. Audience (Andrew)

**Google Auth platform → Audience**: user type **External**. Don't publish yet, and don't add test users; they won't be needed once it is published.

### 5. Data Access (Andrew)

**Google Auth platform → Data Access → Add or Remove Scopes**. Tick these five (type any that are missing under **Manually add scopes**), then **Update** and **Save**:
- `openid`
- `https://www.googleapis.com/auth/userinfo.email`
- `https://www.googleapis.com/auth/userinfo.profile`
- `https://www.googleapis.com/auth/calendar.readonly`
- `https://www.googleapis.com/auth/photospicker.mediaitems.readonly`

These are the scopes the app asks for (`apps/api/app/routers/v1/integrations.py:37-41`). **Note which group Google puts each scope in** (non-sensitive, sensitive or restricted) and tell Claude. Google's docs don't say for the Photos Picker scope; we expect Calendar under sensitive and nothing under restricted.

### 6. The production client (Andrew)

**Google Auth platform → Clients → Create client → Web application**:
- **Name:** `Perfect Day production`.
- **Authorized JavaScript origins:** `https://perfectday.andrewlass.com`, and nothing else.
- **Authorized redirect URIs:** `https://perfectday-api.andrewlass.com/v1/integrations/google/callback`, and nothing else. It must match exactly.
- **Create**, then download the client's JSON file. Keep it in your password manager.

There is no localhost anywhere in this project. Local development keeps using `Perfect Day local` in the old project.

### 7. Publish (Andrew)

**Google Auth platform → Audience → Publish app** → confirm.

- **Expect:** the publishing status reads **In production**. Google may say that verification is needed; leave that for Stage 2.
- **If Publish app is greyed out:** stop, and tell Claude the exact message. Two forum posts from October 2026 report "To publish your app, complete the configuration on the Branding page", with no answer (<https://discuss.google.dev/t/publish-app-disabled-for-a-personal-use-desktop-oauth-app-despite-saved-valid-branding-settings/406258>, <https://discuss.google.dev/t/private-use-desktop-oauth-app-cannot-leave-testing-publish-app-disabled/406968>). Google did ask for a privacy policy (2026-12-23; [roadblock](#roadblock-the-privacy-policy-2026-12-23)). Terms of service are ready too, at `/terms`. If it also wants a real home page, we build that first, then come back to this step. Nothing on the NUC has changed yet, so production keeps working on the old project in the meantime.

### 8. Switch the NUC to the new client (Claude, with Andrew's OK for each sudo step)

**First:** PR #236 (PKCE on the connect flow, row 129) is live, so that step 9's reconnect also tests it. Watch the logs for "Google token exchange failed" during step 9.

**From here on, the NUC's Google connection is broken until step 9.** Do steps 8 and 9 together, at a time when Andrew can reconnect straight away. The Calendar and Photos tokens stored on the NUC belong to the old client, so they stop working the moment the client changes.

Same procedure as [`nuc-ops.md` § B-Config](nuc-ops.md#b-config--change-an-existing-nucs-config):

```bash
# from your PC: copy the new client's JSON over (it holds the client secret)
# (to your home folder there, readable only by you, not to the shared /tmp)
ssh andrew@<NUC_IP> 'umask 077; cat > ~/pd-gcp-oauth-production-client.json' < pd-gcp-oauth-production-client.json
# on the NUC:
cd /opt/perfect-day
sudo ./scripts/nuc/15-update-config.sh --google-client ~/pd-gcp-oauth-production-client.json
shred -u ~/pd-gcp-oauth-production-client.json
sudo ./scripts/nuc/40-update.sh      # the web build bakes in the client ID
```

- `15-update-config.sh` copies `app.env` to `app.env.bak-<timestamp>` before changing it, and refuses a client whose redirect URI or JavaScript origin is not the NUC's.
- `40-update.sh` ends with the smoke test. **Expect** it to pass.

### 9. Sign in and reconnect (Andrew)

1. In the app, sign out, then **Sign in with Google**. **Expect** your own account, with your diaries.
2. Connect Google Calendar on your diary again (and Photos, if it asks). **Expect** Google's "Google hasn't verified this app" screen. Open **Advanced** and continue to Perfect Day, then allow access.
3. **Expect** to be back in the app with Calendar connected.

### 10. Check that it worked (Claude, read-only)

Straight after step 9:
- The NUC's `app.env` has the new client ID (compare its start with the JSON file; never print the secret).
- The Google connection in the database was updated today, with `calendar.readonly` among the granted scopes, and it is not marked revoked.
- The next scan on the diary is `success`, and the worker log since step 9 has no `token_refresh_failed`.

**Result, 2026-12-23:** the new client is in `app.env`, the sign-in button and the connect request. Andrew's sign-in opened the existing account. Calendar was connected at 21:45 UTC and Photos at 21:46, both scopes granted, not revoked. The first scan, 21:57 UTC, was `success` with 311 calendar events, the same number as before the switch. No `token_refresh_failed` or "Google token exchange failed" since the reconnect. The first token refresh with the new client worked: 22:59 UTC, renewed for an hour, and the scan that needed it was `success` with 311 events. Not tried yet: picking a photo from Google Photos.

**8 or more days after step 9** (the real test: on or after 2026-12-31, 2 pm Pacific):
- Every scan since step 9 is `success`, with none `partial` for "Google Calendar is disconnected".
- The worker log has no `token_refresh_failed` since step 9.

If that holds, row 35 is done.

### 11. Tidy up (after step 10's 8-day check passes)

- In the **old** project (`perfect-day-dev-514922`): delete the `Perfect Day NUC` client. Until then, keep it as the rollback. Leave the old project in Testing.
- Update [`docs/local-dev.md`](../docs/local-dev.md) § Google Cloud, [`nuc-ops.md`](nuc-ops.md) § A3 and [`docs/google-photos-picker-setup.md`](../docs/google-photos-picker-setup.md) so that they describe two projects, and mark row 35 done.

### Rollback

Before step 11, run step 8 again with the **old** `Perfect Day NUC` client's JSON file, then reconnect Google as in step 9. The 7-day expiry returns with it.

## Stage 2: verification (only before strangers use the app)

**Backlog: tracker row 138. On hold until Perfect Day has its own domain** (Andrew, 2026-12-23; row 137), because a new home page address or domain has to be verified again. Rewritten 2026-12-23 from Google's pages, linked at each step; read them again before starting.

**What it gives:** no "Google hasn't verified this app" screen and no 100-user limit.

**Do we need it? Not for family.** Google exempts an app "used by only a few users, all of whom are known personally to you" ([exceptions][sensitive]). Do it before strangers are invited.

**The risk:** if Google rejects the request, "users' access to the unapproved sensitive or restricted scopes in the app via OAuth will no longer work" ([FAQ][faq]). Calendar and Photos could stop for everyone until a new request passes, the family included. So apply only when 2.1 is complete.

**Three parts, in this order:** prove the domain (2.2), get the name and logo approved (2.3), then get Calendar and Photos approved (2.4 to 2.6). Google won't take the last part before the branding is published. Only the last part removes the warning screen and the limit.

**Time:** branding takes minutes, or 2-3 business days if a person reviews it. Calendar and Photos take "up to 10 days" on [one page][sensitive] and 10 business days in the [FAQ][faq], and longer if they write back with questions. **Cost:** none expected. The paid security assessment is for restricted scopes ([FAQ][faq]) and ours are both sensitive (checked in the console, 2026-12-23).

### 2.1 Before applying

- [ ] **The domain move is finished** (row 137): home page, privacy policy, terms and `/ai` answer at the new address, and sign-in works there. The privacy policy must be "hosted within the same domain" as the home page ([brand verification][brand]).
- [ ] **The 8-day check passed** (step 10), and the old client is tidied up (step 11).
- [ ] **A photo has been added from Google Photos** on this project. Not tried yet on 2026-12-23.
- [ ] **The calendar permission is as narrow as it can be.** This needs a decision and a code change; see below.
- [ ] **The home page** says what the app does, isn't only a sign-in page, and links to the same privacy policy address as the consent screen ([requirements][requirements]). Live since 2026-12-23 (PR #278).
- [ ] **The privacy policy is true of the app that day**: what is read from Google, why, who receives it, how long it is kept, how it is deleted. Compare it with the running app, and with anything merged since it was last changed.
- [ ] **The data rules below are checked again.**
- [ ] **The buttons follow Google's branding rules** ([requirements][requirements]): "Continue with Google" is Google's own button. Check ours: Connect Google Calendar, Connect Google Photos, Connect Google.
- [ ] **The project has only the production client.** Google suggests deleting clients that aren't ready for production ([brand verification][brand]).
- [ ] **The support and developer contact emails are ones Andrew reads.** Google writes there, and the review pauses until it gets an answer.

**The calendar permission.** Google asks for "an explanation for why a narrower scope isn't sufficient" ([sensitive scopes][sensitive]). Today the app asks for `calendar.readonly` ("See and download any calendar you can access") but only calls `events.list`, which a narrower permission covers. So today we have no good answer.

| What the app does | Narrower permission that covers it |
|---|---|
| Reads events (`calendar_sync.py`, `backfill.py`) | `calendar.events.readonly`, or `calendar.events.owned.readonly` for calendars the person owns |
| Lists the person's calendars, once row 76 ships | `calendar.calendarlist.readonly` |

Sources: [events.list](https://developers.google.com/workspace/calendar/api/v3/reference/events/list), [calendarList.list](https://developers.google.com/workspace/calendar/api/v3/reference/calendarList/list), [all calendar scopes](https://developers.google.com/workspace/calendar/api/auth).

- **Recommended:** ask for `calendar.events.readonly`, and add `calendar.calendarlist.readonly` only if row 76 is live. Google forbids asking for permissions for features that don't exist yet ([data policy][policy]).
- **Not `events.owned.readonly`:** a shared family or school calendar often belongs to someone else.
- **What changes:** `SCOPE_CALENDAR` and the callback in `integrations.py`, `calendar_connection.py`, the diary and profile pages, their tests, `design/05-google-oauth-integrations.md`, and the console's Data Access page. The code looks for the text `calendar.readonly`, so it must accept old and new connections side by side.
- **Expected, not tested:** existing connections keep working until the person reconnects. The connect request sends `include_granted_scopes=true`, so someone who agreed to the old permission may still be shown it. Test with an account that never connected.
- **Photos:** `photospicker.mediaitems.readonly` gives only the photos the person picks. We know of no narrower one.

**The data rules**, read 2026-12-23: Google's [API Services User Data Policy][policy] and [Photos policy][photos-policy]. This is our reading, not Google's decision.

| Rule | Perfect Day |
|---|---|
| Use the data only for features people can see | Drafts, the diary and its photos |
| Pass data on only for such a feature, "and only with the user's consent" | Events go to Anthropic to write drafts. Sign-up asks for that agreement, and drafts wait for it (row 112). Photos are never sent |
| No ads, no selling, no training general AI models | The privacy policy says so. Read Anthropic's terms again too |
| People don't read it, except with agreement, for security or by law | **Check before applying:** the admin panel, the logs and support work must not show anyone's events or photos |
| Encrypted in transit and at rest | Google connections, photos and backups are encrypted. **Check:** event details in the database are not separately encrypted, as the privacy policy says of entry text |
| Tell people and ask again before using data in a new way | Row 133 (accept again), live since 2026-12-27. **Any new use of Google data needs its own line in `CHANGES` (`apps/api/app/core/agreement.py`) and new privacy policy text, live before the first use.** `/privacy` says that we ask people to agree again when a change matters. The [policy](https://developers.google.com/terms/api-services-user-data-policy) (read 2026-12-27) requires doing this; it doesn't ask for a sentence promising it, so the pages point to GitHub for changes (Andrew, 2026-12-27) |
| Not directed at children | Accounts are for adults |
| Photos: for "storing, editing, printing, exporting, and sharing" photos, and not "a general purpose photo gallery app" | Photos go with diary entries. The Photos page can look like a gallery, so the reasons and the video lead with adding a photo to an entry |

### 2.2 Prove the domain is ours (Andrew, with Claude)

1. Open [Search Console](https://search.google.com/search-console) with the Google account that owns project `perfect-day-518620`. It must be an Owner or Editor of the project.
2. Add a property, choose **Domain**, and type the new domain without `www`.
3. Google shows a TXT record. Claude adds it in Cloudflare, with Andrew's OK. Leave it there afterwards.
4. Click **Verify**.

**Check:** `dig +short TXT <domain>` shows the record, and Search Console says ownership is verified. Do the same for every domain under Authorized domains, `andrewlass.com` included if it is still listed.

### 2.3 Name and logo (Andrew)

1. Open [Branding](https://console.cloud.google.com/auth/branding?project=perfect-day-518620).
2. Fill in the app name, support email, developer contact, the new home page, privacy policy and terms addresses, and the new authorized domain. Upload the logo: `~/perfect-day-logo-120.png` on Andrew's PC.
3. Click **Verify Branding**. If it finds problems, fix them or ask for a manual review.
4. When it says **Ready to publish**, click **Publish branding** within 7 days, or it has to be verified again.

Branding can't be changed while a check is running ([brand verification][brand]).

**Check:** connecting Google shows the name and logo. The warning screen is still there; that is expected.

### 2.4 The written reasons

Drafts, to match to the permissions chosen in 2.1:

> **calendar.events.readonly:** Perfect Day is a private family diary. It reads the user's calendar events (title, time, place, notes and guests) to write draft diary entries, which the user reviews, edits and publishes. The app never creates, changes or deletes events, so it asks for read-only access. Availability-only scopes don't include titles or places, which are what an entry is written from. `calendar.events.owned.readonly` leaves out calendars other people share with the user, such as a family or school calendar.

> **calendar.calendarlist.readonly** (only if row 76 is live): Shows the user the names of their calendars so they can choose which ones the diary reads. No events scope lists calendars.

> **photospicker.mediaitems.readonly:** Lets the user add photos to a diary entry with Google's own picker. The app receives only the photos the user picks and cannot see the rest of their library. We know of no narrower scope for the Photos Picker API.

Don't give the shared-calendar reason unless the app can read shared calendars by then (row 76). Until then it reads only the main calendar.

### 2.5 The video (Andrew records, Claude writes the script)

**Use a made-up family:** a new Google account with invented calendar events and photos of things, not people. Never show a real diary, calendar or child: the video goes on YouTube. That account uses one of the 100 places.

Google's [video rules](https://support.google.com/cloud/answer/13804565) and [submission page][sensitive] ask for all of this, in English, with spoken or written notes:

1. The home page at its address, then signing in, including **Continue with Google**.
2. **Connect Google Calendar:** the whole consent screen, with the language set to English at the bottom left, the app name, and every permission we asked for.
3. The address bar on the consent screen, with the client ID readable: `382347301176-0cvb1dufdvt7ipgv511qdr84fnpmb2s0`.
4. A scan, and the draft written from an invented event. If row 76 is live, choosing calendars too.
5. **Connect Google Photos**, its consent screen, picking a photo, and the photo on the entry. Then the same from the Photos page: they ask for "all points of integration".
6. Disconnecting Google in Profile. Not required, but it shows people can end the access.

Upload it to YouTube as **Unlisted**.

**Check:** open the link in a private window. Watch it once for anything real: names, email addresses, other tabs, notifications.

### 2.6 Submit (Andrew)

1. In [Data Access](https://console.cloud.google.com/auth/scopes?project=perfect-day-518620), the permissions must match exactly what the app asks for, no more and no fewer.
2. Open the **Verification Center** in the same menu. Paste the reasons, the video link and up to three links to documentation (`/privacy`, `/ai`).
3. Submit.

### 2.7 While Google reviews

- Look at the support and developer contact inboxes daily, spam included, and at the Verification Center. Claude drafts the answers; Andrew sends them.
- Don't change the domain, the branding or the permissions, or ask for new ones.
- If they ask for access to try the app, offer the made-up account.

### 2.8 Check that it worked

- [ ] The Verification Center shows the branding and data access as verified.
- [ ] An account that never connected sees no warning screen, for Calendar and for Photos.
- [ ] Andrew's own connection still works: a scan is `success` and the log has no `token_refresh_failed`.
- [ ] The 100-user limit no longer applies, read in the console.
- [ ] This page, tracker row 138 and `docs/local-dev.md` are up to date.

**If Google says no:** fix what the email names and submit again; "all required materials need to be resubmitted" ([FAQ][faq]). Meanwhile, check whether scans still work. If they stopped, tell the families affected; they can still write entries and upload photos by hand. The old project is not a way back for them: it is in Testing.

### 2.9 Afterwards

- **A new permission needs approval before the app asks for it.** Otherwise the warning screen and the limit come back ([changes to an approved app][changes]).
- **A new name, logo, home page, privacy policy link or redirect address** needs the branding check again. People see the old branding until it passes, with no warning screen ([same page][changes]).

[sensitive]: https://developers.google.com/identity/protocols/oauth2/production-readiness/sensitive-scope-verification
[brand]: https://developers.google.com/identity/protocols/oauth2/production-readiness/brand-verification
[requirements]: https://support.google.com/cloud/answer/13464321
[faq]: https://support.google.com/cloud/answer/13463817
[changes]: https://support.google.com/cloud/answer/13464018
[policy]: https://developers.google.com/terms/api-services-user-data-policy
[photos-policy]: https://developers.google.com/photos/support/api-policy

## Not known (2026-12-14, updated 2026-12-23)

- Whether a rejection cuts off connections that already work, or only new ones. Google's wording covers both (Stage 2).
- Whether the narrower calendar permissions are also in the sensitive group. The Data Access page says when they are added.
- Whether Google's reviewers ask to sign in to the app.
- Whether Google also requires the terms of service link: both links were ready when publishing worked (2026-12-23).
- Whether a project can go back from In production to Testing. Google's pages don't describe it.
- Whether a connection made under Testing keeps its 7-day clock after publishing. Only a community guide says so (<https://github.com/MankhongGarden/google-oauth-nonexpiring-refresh-token>). It doesn't matter for this plan, because the new project means connecting again anyway.
- What the Google sign-in screen shows (the app name or the domain) before brand verification. Step 9 shows it.
- Whether Google counts a person who signs in with Google but never connects Calendar or Photos against the 100-user limit. Its wording ties the limit to sensitive scopes, so we expect not.

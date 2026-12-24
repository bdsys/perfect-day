// The "real visitor" check (tracker row 135): every 15 minutes, from two places, a browser
// signs in as the test account, opens its diary and entry, and waits for the photo.
// The account holds made-up data only (scripts/grafana/real_visitor_account.py). Its password
// is the Synthetic Monitoring secret pd-real-visitor-password and is never in this file.
//
// Run it locally against the dev stack (deploy/grafana/README.md § Real-visitor check):
//   docker run --rm --network host -v "$PWD/deploy/grafana/synthetic:/s" \
//     grafana/k6:latest-with-browser run -e BASE=http://localhost:3000 \
//     --secret-source=mock=pd-real-visitor-password=<dev password> /s/real-visitor.js
import { browser } from 'k6/browser';
import secrets from 'k6/secrets';
import { fail } from 'k6';

export const options = {
  scenarios: {
    ui: {
      executor: 'shared-iterations',
      options: { browser: { type: 'chromium' } },
    },
  },
};

const BASE = (__ENV.BASE || 'https://perfectday.andrewlass.com').replace(/\/$/, '');
const EMAIL = 'real-visitor-check@example.com';
const LIMIT_MS = 30000; // slower than this counts as a failure, even if every step worked
const STEP_MS = 15000;

export default async function () {
  const password = await secrets.get('pd-real-visitor-password');
  const started = Date.now();
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await context.newPage();
  try {
    await page.goto(`${BASE}/login`, { timeout: STEP_MS });
    await page.locator('#email').fill(EMAIL);
    await page.locator('#password').fill(password);
    await page.locator('button[type=submit]').click();
    await page.waitForURL(/\/diaries$/, { timeout: STEP_MS });

    await page.getByText('Synthetic check', { exact: true }).click();
    await page.waitForURL(/\/diaries\/[^/]+$/, { timeout: STEP_MS });

    await page.getByText('Synthetic check entry', { exact: true }).click();
    await page.waitForURL(/\/entries\/[^/]+$/, { timeout: STEP_MS });

    await page.waitForFunction(
      () => {
        const img = document.querySelector('ul.photo-grid img.thumbnail');
        return img !== null && img.complete && img.naturalWidth > 0;
      },
      { timeout: STEP_MS },
    );

    const took = Date.now() - started;
    if (took > LIMIT_MS) {
      fail(`sign-in to photo took ${took} ms, over ${LIMIT_MS} ms`);
    }
  } finally {
    // Sign out, so each run's session ends now rather than in 30 days. Not part of the
    // result: a run that never signed in has nothing to end, and the log says if it failed.
    try {
      if (!page.url().endsWith('/login')) {
        await page.getByRole('button', { name: 'Account menu' }).click({ timeout: 5000 });
        await page.getByRole('menuitem', { name: 'Sign out' }).click({ timeout: 5000 });
        await page.waitForURL(/\/login$/, { timeout: 5000 });
      }
    } catch (e) {
      console.warn(`sign-out failed: ${e}`);
    }
    await page.close();
    await context.close();
  }
}

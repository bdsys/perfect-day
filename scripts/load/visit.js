// The load test's visit (tracker row 135 item 6): one family member, once a minute, signs in
// (the first time) or refreshes, then opens home, their diary, an entry and its photos. The
// calls are production's own, from Grafana's 7-day route counts on 2026-12-27.
//
// Run it only through scripts/load/run.py, which starts a throwaway API with made-up accounts
// (scripts/load/README.md). It refuses any target but this machine: never the NUC.
// k6 2.4.0: run.py runs that release's binary on this machine (pinned checksum);
// scripts/tests/load-visit.test.sh inspects it with the grafana/k6:2.4.0 image.
//
//   SCENARIO=visits    1 to PEAK people over MINUTES (default 30 over 10), each visiting once
//                      a minute until the end.
//   SCENARIO=sign-ins  PEAK people sign in at the same moment, once, and nothing else:
//                      signing in is the heaviest call (argon2, about 64 MB each).
import http from 'k6/http';
import { sleep } from 'k6';
import { SharedArray } from 'k6/data';

const BASE = __ENV.BASE || '';
if (!/^http:\/\/(127\.0\.0\.1|localhost):\d+$/.test(BASE)) {
  throw new Error(
    `refusing: BASE must be http://127.0.0.1:<port> or http://localhost:<port>, not '${BASE}'`,
  );
}
const SCENARIO = __ENV.SCENARIO || 'visits';
const PEAK = Number(__ENV.PEAK || 30);
const MINUTES = Number(__ENV.MINUTES || 10);
if (!Number.isInteger(PEAK) || PEAK < 1 || !Number.isInteger(MINUTES) || MINUTES < 2) {
  throw new Error('refusing: PEAK must be a whole number from 1, MINUTES from 2');
}
const SCENARIOS = {
  visits: {
    executor: 'ramping-vus',
    exec: 'visit',
    startVUs: 1,
    stages: [
      { duration: `${MINUTES - 1}m`, target: PEAK },
      { duration: '1m', target: PEAK },
    ],
  },
  'sign-ins': { executor: 'per-vu-iterations', exec: 'signInOnce', vus: PEAK, iterations: 1 },
};
if (!(SCENARIO in SCENARIOS)) {
  throw new Error(`refusing: SCENARIO must be one of ${Object.keys(SCENARIOS)}, not '${SCENARIO}'`);
}
export const options = { scenarios: { [SCENARIO]: SCENARIOS[SCENARIO] } };

// [{email, password, diary_id, entry_ids, photo_ids}], photo_ids in entry order
const ACCOUNTS = new SharedArray('accounts', () => JSON.parse(open(__ENV.ACCOUNTS)));
const ORIGIN = 'http://localhost:3000'; // the refresh call checks it, as from the web app
const PAGE_PAUSE_S = 3;
const VISIT_EVERY_S = 60; // one visit a minute: about 25 requests each

// Per person (each k6 VU has its own copy of these).
let token = null;
let refreshCookie = null;

function account() {
  return ACCOUNTS[(__VU - 1) % ACCOUNTS.length];
}

function keep(res) {
  if (res.status !== 200) {
    token = null;
    return;
  }
  token = res.json('access_token');
  const cookies = res.cookies.refresh_token;
  refreshCookie = cookies && cookies.length ? cookies[0].value : null;
}

function signIn() {
  const a = account();
  keep(
    http.post(`${BASE}/v1/auth/login`, JSON.stringify({ email: a.email, password: a.password }), {
      headers: { 'Content-Type': 'application/json', Origin: ORIGIN },
      tags: { step: 'sign-in' },
    }),
  );
}

function refresh() {
  // The API marks the cookie Secure, so k6 won't send it over http by itself: send it here.
  keep(
    http.post(`${BASE}/v1/auth/refresh`, null, {
      headers: { Origin: ORIGIN },
      cookies: { refresh_token: refreshCookie },
      tags: { step: 'refresh' },
    }),
  );
}

function params(step, extra = {}) {
  return { headers: { Authorization: `Bearer ${token}`, Origin: ORIGIN }, tags: { step }, ...extra };
}

function getAll(step, paths) {
  http.batch(paths.map((p) => ['GET', `${BASE}${p}`, null, params(step)]));
}

export function signInOnce() {
  signIn();
}

export function visit() {
  const started = Date.now();
  if (token && refreshCookie) {
    refresh();
  }
  if (!token) {
    signIn();
  }
  if (token) {
    const a = account();
    const d = a.diary_id;
    getAll('home', ['/v1/auth/me', '/v1/auth/me/plan', '/v1/integrations', '/v1/feed/summary', '/v1/diaries']);
    sleep(PAGE_PAUSE_S);
    getAll('diary', [
      `/v1/diaries/${d}`,
      `/v1/diaries/${d}/entries`,
      `/v1/diaries/${d}/entries/ai-status`,
      `/v1/diaries/${d}/scan`,
      `/v1/diaries/${d}/coming-up`,
      `/v1/diaries/${d}/on-this-day`,
    ]);
    http.post(`${BASE}/v1/diaries/${d}/entries/seen`, null, params('diary'));
    sleep(PAGE_PAUSE_S);
    const i = Math.floor(Math.random() * a.entry_ids.length);
    const e = a.entry_ids[i];
    getAll('entry', [
      `/v1/entries/${e}`,
      `/v1/entries/${e}/photo-imports`,
      `/v1/entries/${e}/talk`,
      `/v1/entries/${e}/photo-shares`,
    ]);
    const each = a.photo_ids.length / a.entry_ids.length;
    const photos = a.photo_ids.slice(i * each, (i + 1) * each);
    http.batch(
      photos.map((p) => [
        'GET',
        `${BASE}/v1/photos/${p}?kind=thumb`,
        null,
        params('photo', { responseType: 'none' }),
      ]),
    );
  }
  const left = VISIT_EVERY_S - (Date.now() - started) / 1000;
  if (left > 0) {
    sleep(left);
  }
}

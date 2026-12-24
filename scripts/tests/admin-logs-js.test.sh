#!/usr/bin/env bash
# Tests for the admin Logs page's script (apps/api/app/admin/static/logs.js, tracker
# row 117) in jsdom: the refresh adds only new rows, flashed, and stops when paused or on
# older pages; ages fade; the side panel shows a line pretty and raw, as text only.
# Row 120: the Every choice (10 s, 30 s, 1 min, 5 min, kept per browser) and the bar.
# Needs apps/web's node_modules (jsdom), which CI installs before make test-scripts.
# Usage: bash scripts/tests/admin-logs-js.test.sh
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
JSDOM="${ROOT}/apps/web/node_modules/jsdom"
if [ ! -d "${JSDOM}" ]; then
    # A worktree may share the main checkout's node_modules.
    JSDOM="$(cd "${ROOT}" && git rev-parse --path-format=absolute --git-common-dir)/../apps/web/node_modules/jsdom"
fi
[ -d "${JSDOM}" ] || { echo "admin-logs-js: jsdom missing (npm ci in apps/web)"; exit 1; }
JSDOM="${JSDOM}" SCRIPT="${ROOT}/apps/api/app/admin/static/logs.js" node - <<'NODE'
const { JSDOM } = require(process.env.JSDOM);
const fs = require("fs");
const src = fs.readFileSync(process.env.SCRIPT, "utf8");
let fails = 0;
// A promise that never settles lets node exit early with code 0: count that as a failure.
let finished = false;
process.on("exit", (code) => { if (!finished && code === 0) { console.log("admin-logs-js: stopped before the end"); process.exitCode = 1; } });
const ok = (cond, what) => { console.log((cond ? "  ok   " : "  FAIL ") + what); if (!cond) fails++; };

const row = (key, time, sev, msg, extra = "") => {
  const rec = JSON.stringify({ tag: "perfect-day/api", time, data: { service: "api", severity: sev, message: msg, stream: "stderr" } })
    .replace(/&/g, "&amp;").replace(/'/g, "&#39;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  return `<tr class="sev-${sev} age-0${extra}" data-key="${key}" data-time="${time}" data-record='${rec}'><td>t</td><td>api</td><td>${sev}</td><td class="log-message">${msg.replace(/</g, "&lt;")}</td><td><button type="button" class="row-open">Details</button></td></tr>`;
};
const T1 = "2026-12-17T10:00:00.123456+00:00", T2 = "2026-12-17T10:00:05+00:00";
const page = (live) => `<!doctype html><body>
<div id="log-live" data-live="${live}" data-query="severity=error&amp;since=24h" data-now="${T1}" hidden><button id="log-pause">Pause</button><label>Every <select id="log-every"><option value="10">10 s</option><option value="30">30 s</option><option value="60">1 min</option><option value="300">5 min</option></select></label><progress id="log-next" max="10" value="0"></progress><span id="log-live-status"></span></div>
<table class="log-lines"><tbody id="log-rows">${row("k1", T1, "error", "first")}</tbody></table>
<p id="log-older" hidden><a href="/logs">Older</a></p>
<aside id="log-panel" hidden><div class="log-panel-bar"><button data-tab="pretty" aria-pressed="true">Pretty</button><button data-tab="raw" aria-pressed="false">Raw</button><button id="log-copy">Copy</button><span id="log-copy-status"></span><a id="log-add-rule" href="/log-rules/new">Add</a><button id="log-close">Close</button></div><div id="log-panel-body"></div></aside>
</body>`;

function load(live, fetchImpl, before) {
  const dom = new JSDOM(page(live), { runScripts: "outside-only", url: "http://admin.test/logs" });
  const w = dom.window;
  w.fetch = fetchImpl;
  // A clock the tests move (row 120): the page counts real time, not calls.
  w.__now = Date.parse("2026-12-18T00:00:00Z");
  w.Date.now = () => w.__now;
  if (before) before(w);
  w.setInterval = () => 0; // the test calls tick() itself
  w.eval(src);
  w.document.dispatchEvent(new w.Event("DOMContentLoaded"));
  return w;
}

(async () => {
  // Refresh: asks for lines at or after the newest shown, keeps the filters, skips rows it has.
  let asked = null;
  const w = load("1", async (url) => { asked = url; return { ok: true, status: 200, text: async () => row("k1", T1, "error", "first") + row("k2", T2, "critical", "second") }; });
  ok(!w.document.getElementById("log-live").hidden, "the live bar shows when the page refreshes");
  await w.pdLogs.tick();
  const overlap = new Date(Date.parse(T1) - 5 * 60000).toISOString();
  ok(asked && asked.startsWith("/logs/rows?severity=error&since=24h&after=") && asked.includes(encodeURIComponent(overlap)), "asks for rows from 5 minutes before the newest shown, with the filters (" + asked + ")");
  const keys = [...w.document.querySelectorAll("#log-rows tr")].map((r) => r.dataset.key);
  ok(JSON.stringify(keys) === '["k2","k1"]', "adds only the new row, on top (" + keys + ")");
  ok(w.document.querySelector('tr[data-key="k2"]').classList.contains("is-new"), "a new row is flashed");
  ok(!w.document.querySelector('tr[data-key="k1"]').classList.contains("is-new"), "an old row is not");

  // A line stored late (older than the top row) still appears, in time order.
  const T0 = "2026-12-17T09:59:58+00:00";
  const late = load("1", async () => ({ ok: true, status: 200, text: async () => row("k2", T2, "critical", "second") + row("k0", T0, "error", "late traceback") }));
  await late.pdLogs.tick();
  const order = [...late.document.querySelectorAll("#log-rows tr")].map((r) => r.dataset.key);
  ok(JSON.stringify(order) === '["k2","k1","k0"]', "a late line is added in time order (" + order + ")");
  ok(late.document.querySelector('tr[data-key="k0"]').classList.contains("is-new"), "and flashed");

  // Pause stops the refresh.
  let calls = 0;
  const p = load("1", async () => { calls++; return { ok: true, status: 200, text: async () => "" }; });
  p.document.getElementById("log-pause").click();
  await p.pdLogs.tick();
  ok(calls === 0, "paused: no refresh");
  ok(p.document.getElementById("log-pause").textContent === "Resume", "the button says Resume");

  // Older pages don't refresh.
  let oc = 0;
  const o = load("0", async () => { oc++; return { ok: true, status: 200, text: async () => "" }; });
  await o.pdLogs.tick();
  ok(oc === 0 && o.document.getElementById("log-live").hidden, "an older page doesn't refresh");

  // Ages fade.
  const a = load("1", async () => ({ ok: true, status: 200, text: async () => "" }));
  a.pdLogs.updateAges(new Date(Date.parse(T1) + 3 * 3600 * 1000));
  const cls = a.document.querySelector('tr[data-key="k1"]').className;
  ok(cls.includes("age-3") && !cls.includes("age-0"), "three hours later the row is age-3 (" + cls + ")");

  // Side panel: text only, pretty and raw.
  const evil = '<img src=x onerror="window.pwned=1"> {"x": 1}';
  const s = load("1", async () => ({ ok: true, status: 200, text: async () => row("k3", T2, "error", evil) }));
  await s.pdLogs.tick();
  s.document.querySelector('tr[data-key="k3"] .row-open').click();
  const panel = s.document.getElementById("log-panel");
  ok(!panel.hidden, "Details opens the side panel");
  ok(panel.querySelector("img") === null && !s.pwned, "a line's HTML stays text");
  ok(panel.textContent.includes(evil), "the pretty view shows the whole message");
  ok(panel.textContent.includes("perfect-day/api") || panel.textContent.includes("stderr"), "the pretty view shows the record's fields");
  let polled = 0;
  s.fetch = async () => { polled++; return { ok: true, status: 200, text: async () => "" }; };
  await s.pdLogs.tick();
  ok(polled === 0, "no refresh while the panel is open");
  s.document.querySelector('[data-tab="raw"]').click();
  const raw = panel.querySelector("pre");
  ok(raw && JSON.parse(raw.textContent).tag === "perfect-day/api", "the raw view is the whole record as JSON");
  const add = s.document.getElementById("log-add-rule").getAttribute("href");
  ok(add.startsWith("/log-rules/new?service=api&contains=") && decodeURIComponent(add.split("contains=")[1]).length <= 80, "Add rule links with the service and the line's start (" + add + ")");
  delete s.navigator.clipboard;
  s.document.execCommand = () => false;
  s.document.getElementById("log-copy").click();
  const sel = s.getSelection().toString();
  ok(sel.includes("perfect-day/api"), "without a clipboard (plain http) Copy selects the raw record");
  ok(/Ctrl\+C|⌘C/.test(s.document.getElementById("log-copy-status").textContent), "and says to press Ctrl+C (" + s.document.getElementById("log-copy-status").textContent + ")");
  s.document.getElementById("log-close").click();
  ok(panel.hidden, "Close hides the panel");

  // A JSON message gets its fields shown.
  const j = load("1", async () => ({ ok: true, status: 200, text: async () => row("k4", T2, "error", '{"event": "scan_failed", "diary": "abc"}') }));
  await j.pdLogs.tick();
  j.document.querySelector('tr[data-key="k4"] .row-open').click();
  const dts = [...j.document.querySelectorAll("#log-panel dt")].map((d) => d.textContent);
  ok(dts.includes("event") && dts.includes("diary"), "a JSON message's fields are listed (" + dts + ")");

  // Add rule leaves out the timestamp at the start of a line.
  const prefill = async (msg) => {
    const x = load("1", async () => ({ ok: true, status: 200, text: async () => row("kp", T2, "error", msg) }));
    await x.pdLogs.tick();
    x.document.querySelector('tr[data-key="kp"] .row-open').click();
    return decodeURIComponent(x.document.getElementById("log-add-rule").getAttribute("href").split("contains=")[1]);
  };
  const cases = [
    ['time="2026-12-17T00:53:51Z" level=error msg="error unmounting container abc"', "error unmounting container abc"],
    ["2026-12-17 00:13:53.001 UTC [27] ERROR:  duplicate key value", "ERROR:  duplicate key value"],
    ["[2026-12-16 22:28:28,898: ERROR/MainProcess] consumer: Cannot connect", "consumer: Cannot connect"],
    ["\u001b[2m2026-12-17T00:19:26.714164Z\u001b[0m \u001b[31mERROR\u001b[0m \u001b[2mgarage_api\u001b[0m: request failed", ": request failed"],
    ["[UFW BLOCK] IN=eno1 SRC=192.168.1.5", "[UFW BLOCK] IN=eno1 SRC=192.168.1.5"],
    ["Traceback (most recent call last):\n  File \"x\", line 1", "Traceback (most recent call last):"],
  ];
  for (const [msg, want] of cases) {
    const got = await prefill(msg);
    ok(got === want, "Add rule pre-fills " + JSON.stringify(want) + " (got " + JSON.stringify(got) + ")");
  }


  // ---- Row 120: how often, and when the next refresh is ----
  const counter = () => { const c = { n: 0 }; c.fetch = async () => { c.n++; return { ok: true, status: 200, text: async () => "" }; }; return c; };
  const settle = () => new Promise((r) => setTimeout(r, 0));
  const choose = (w, v) => { const el = w.document.getElementById("log-every"); el.value = v; el.dispatchEvent(new w.Event("change")); };
  const bar = (w) => w.document.getElementById("log-next");
  const said = (w) => w.document.getElementById("log-live-status").textContent;
  const steps = async (w, k) => { for (let i = 0; i < k; i++) { w.__now += 1000; await w.pdLogs.step(); } await settle(); };

  // 10 s by default: one refresh on the 10th second, the bar counts up to it.
  let k1 = counter();
  const d = load("1", k1.fetch);
  ok(d.pdLogs.every() === 10 && bar(d).max === 10, "10 s by default (every=" + d.pdLogs.every() + ", max=" + bar(d).max + ")");
  await steps(d, 9);
  ok(k1.n === 0 && bar(d).value === 9, "10 s: no refresh after 9 seconds, bar at 9 (" + k1.n + ", " + bar(d).value + ")");
  await steps(d, 1);
  ok(k1.n === 1 && bar(d).value === 0, "10 s: refreshes on the 10th second and the bar starts again (" + k1.n + ", " + bar(d).value + ")");

  // 30 s: no refresh at 29, one at 30; stored; status says so.
  let k2 = counter();
  const c = load("1", k2.fetch);
  choose(c, "30");
  ok(c.localStorage.getItem("pd-admin-logs-every") === "30", "the choice is kept in this browser");
  ok(said(c).includes("every 30 seconds"), "status names 30 seconds (" + said(c) + ")");
  await steps(c, 29);
  ok(k2.n === 0 && bar(c).value === 29 && bar(c).max === 30, "30 s: bar at 29 of 30, no refresh yet (" + k2.n + ", " + bar(c).value + "/" + bar(c).max + ")");
  await steps(c, 1);
  ok(k2.n === 1, "30 s: refreshes on the 30th second (" + k2.n + ")");

  // Remembered: a later visit starts at 5 minutes.
  let k3 = counter();
  const r = load("1", k3.fetch, (w) => w.localStorage.setItem("pd-admin-logs-every", "300"));
  ok(r.pdLogs.every() === 300 && r.document.getElementById("log-every").value === "300" && bar(r).max === 300, "a kept choice of 5 minutes is used on the next visit");
  ok(said(r).includes("every 5 minutes"), "status names 5 minutes (" + said(r) + ")");
  await steps(r, 60);
  ok(k3.n === 0, "5 min: no refresh after a minute");

  // A stored value that isn't a choice falls back to 10 s.
  const u = load("1", counter().fetch, (w) => w.localStorage.setItem("pd-admin-logs-every", "7"));
  ok(u.pdLogs.every() === 10 && u.document.getElementById("log-every").value === "10", "an unknown kept value means 10 s");

  // Storage refused (private browsing): still refreshes, the choice still works for this visit.
  let k4 = counter();
  const x = load("1", k4.fetch, (w) => Object.defineProperty(w, "localStorage", { get() { throw new Error("denied"); } }));
  ok(x.pdLogs.every() === 10, "no storage: 10 s");
  choose(x, "60");
  ok(x.pdLogs.every() === 60 && said(x).includes("every 1 minute"), "no storage: the choice still applies (" + said(x) + ")");
  await steps(x, 60);
  ok(k4.n === 1, "no storage: refreshes after a minute (" + k4.n + ")");

  // Changing the choice mid-way starts the bar again, without a refresh.
  let k5 = counter();
  const m = load("1", k5.fetch);
  await steps(m, 7);
  choose(m, "30");
  ok(bar(m).value === 0 && k5.n === 0, "changing the choice empties the bar and doesn't refresh");

  // Paused: the bar empties and says so; Resume refreshes at once.
  let k6 = counter();
  const q = load("1", k6.fetch);
  await steps(q, 4);
  q.document.getElementById("log-pause").click();
  await steps(q, 20);
  ok(k6.n === 0 && bar(q).value === 0 && said(q) === "Paused.", "paused: no refresh, bar empty, says Paused. (" + k6.n + ", " + bar(q).value + ", " + said(q) + ")");
  q.document.getElementById("log-pause").click();
  await settle();
  ok(k6.n === 1 && bar(q).value === 0, "Resume refreshes at once and starts the bar again (" + k6.n + ")");

  // Details open: the bar stops and says why; Close refreshes at once.
  let k7 = counter();
  const z = load("1", async () => ({ ok: true, status: 200, text: async () => row("k9", T2, "error", "x") }));
  await z.pdLogs.tick();
  z.document.querySelector('tr[data-key="k9"] .row-open').click();
  z.fetch = k7.fetch;
  await steps(z, 15);
  ok(k7.n === 0 && bar(z).value === 0 && said(z) === "Paused while Details is open.", "Details open: no refresh, bar empty, says why (" + said(z) + ")");
  z.document.getElementById("log-close").click();
  await settle();
  ok(k7.n === 1, "Close refreshes at once (" + k7.n + ")");

  // A refresh slower than the interval: never two requests at once.
  let slow = 0;
  const sl = load("1", () => { slow++; return new Promise(() => {}); });
  for (let i = 0; i < 25; i++) { sl.__now += 1000; sl.pdLogs.step(); }
  await settle();
  ok(slow === 1, "a slow refresh isn't asked for twice (" + slow + ")");

  // A failed refresh names the chosen interval.
  const f = load("1", async () => ({ ok: false, status: 502, text: async () => "" }));
  choose(f, "60");
  await steps(f, 60);
  ok(said(f) === "Couldn't refresh; trying again in 1 minute.", "a failed refresh says when it tries again (" + said(f) + ")");

  // An older page: no bar running, no refresh.
  let k8 = counter();
  const old = load("0", k8.fetch);
  await steps(old, 30);
  ok(k8.n === 0, "an older page never refreshes");


  // Review fix: a phone asleep, or a background tab, runs no timers. Coming back, the page
  // refreshes at once if it's due, not after another full interval.
  let k9 = counter();
  const zz = load("1", k9.fetch);
  choose(zz, "300");
  await steps(zz, 10);
  zz.__now += 2 * 3600 * 1000; // two hours with the timers frozen
  await steps(zz, 1);
  ok(k9.n === 1, "back after two hours: the next second refreshes (" + k9.n + ")");
  let k10 = counter();
  const vv = load("1", k10.fetch);
  choose(vv, "300");
  vv.__now += 3600 * 1000;
  Object.defineProperty(vv.document, "visibilityState", { value: "visible", configurable: true });
  vv.document.dispatchEvent(new vv.Event("visibilitychange"));
  await settle();
  ok(k10.n === 1, "the tab shown again after an hour refreshes at once (" + k10.n + ")");
  let k11 = counter();
  const vq = load("1", k11.fetch);
  vq.document.getElementById("log-pause").click();
  vq.__now += 3600 * 1000;
  Object.defineProperty(vq.document, "visibilityState", { value: "visible", configurable: true });
  vq.document.dispatchEvent(new vq.Event("visibilitychange"));
  await settle();
  ok(k11.n === 0, "shown again while paused: no refresh");

  // The device clock set back an hour (a time sync): refreshing carries on.
  let k12 = counter();
  const back = load("1", k12.fetch);
  await steps(back, 3);
  back.__now -= 3600 * 1000;
  await steps(back, 11); // one second to notice the jump, then a full 10
  ok(k12.n === 1, "a clock set back doesn't stop refreshing (" + k12.n + ")");

  // Review fix: a request that never answers gives up after 30 s and says so; the next one runs.
  const timers = [];
  let hung = 0;
  const hh = load("1", (url, opts) => { hung++; return new Promise((_, reject) => { if (opts && opts.signal) opts.signal.addEventListener("abort", () => reject(new Error("aborted"))); }); },
    (w) => { const real = w.setTimeout.bind(w); w.setTimeout = (fn, ms) => { if (ms === 30000) { timers.push(fn); return 0; } return real(fn, ms); }; });
  for (let i = 0; i < 10; i++) { hh.__now += 1000; hh.pdLogs.step(); } // not awaited: it hangs
  await settle();
  ok(hung === 1 && timers.length === 1, "a refresh is given 30 seconds (" + hung + ", " + timers.length + ")");
  timers[0]();
  await settle(); await settle();
  ok(said(hh) === "Couldn't refresh; trying again in 10 seconds.", "a hung refresh says it failed (" + said(hh) + ")");
  for (let i = 0; i < 10; i++) { hh.__now += 1000; hh.pdLogs.step(); }
  await settle();
  ok(hung === 2, "and the next one is asked for (" + hung + ")");

  // ---- A page left open: the table stops growing at 500 rows ----
  const base = Date.parse("2026-12-17T11:00:00Z");
  const many = (from, count) => { // oldest first in `from`; the server sends newest first
    let html = "";
    for (let i = from + count - 1; i >= from; i--) html += row("n" + i, new Date(base + i * 1000).toISOString(), "error", "line " + i);
    return html;
  };
  const shownKeys = (w) => [...w.document.querySelectorAll("#log-rows tr")].map((r) => r.dataset.key);
  let send = "";
  const g = load("1", async () => ({ ok: true, status: 200, text: async () => send }));
  const older = g.document.getElementById("log-older");
  for (let b = 0; b < 2; b++) { send = many(b * 200, 200); await g.pdLogs.tick(); }
  ok(shownKeys(g).length === 401 && older.hidden, "under 500 rows nothing is dropped, and nothing is older (" + shownKeys(g).length + ")");
  send = many(400, 200);
  await g.pdLogs.tick();
  const left = shownKeys(g);
  ok(left.length === 500 && left[0] === "n599" && left[499] === "n100", "past 500 the oldest rows go (" + left.length + ", " + left[0] + " to " + left[left.length - 1] + ")");
  const lastTime = g.document.querySelector('tr[data-key="n100"]').dataset.time;
  ok(!older.hidden && older.querySelector("a").getAttribute("href") === "/logs?severity=error&since=24h&before=" + encodeURIComponent(lastTime), "Older starts right after the last row left (" + older.querySelector("a").getAttribute("href") + ")");
  // Whatever the page's attributes hold, Older stays a /logs address with every value escaped.
  const hostile = load("1", async () => ({ ok: true, status: 200, text: async () => many(0, 501) }));
  hostile.document.getElementById("log-live").setAttribute("data-query", 'service="><img src=x onerror=alert(1)>&since=javascript:alert(1)');
  await hostile.pdLogs.tick();
  const link = hostile.document.querySelector("#log-older a");
  ok(link.pathname === "/logs" && link.protocol === "http:" && !/[<>"]|javascript:/.test(link.getAttribute("href")) && hostile.document.querySelector("img") === null, "Older can't carry markup or a script (" + link.getAttribute("href") + ")");
  // The refresh asks for the last 5 minutes again, so it is sent rows it just dropped.
  send = many(400, 200) + many(50, 50);
  await g.pdLogs.tick();
  ok(JSON.stringify(shownKeys(g)) === JSON.stringify(left), "a dropped row isn't added again");
  ok(said(g) === "Refreshing every 10 seconds.", "nor counted as new (" + said(g) + ")");
  send = many(600, 1) + many(399, 1).replace("n399", "late399");
  await g.pdLogs.tick();
  ok(shownKeys(g).length === 500 && shownKeys(g)[0] === "n600" && shownKeys(g).includes("late399"), "new and late lines still arrive");

  // ---- Stopped: the page is left alone, not rewritten every second ----
  const quiet = async (w, what, why) => {
    await steps(w, 1);
    let changes = 0;
    const watch = new w.MutationObserver((list) => { changes += list.length; });
    watch.observe(w.document.getElementById("log-live"), { subtree: true, childList: true, characterData: true, attributes: true });
    await steps(w, 5);
    changes += watch.takeRecords().length;
    watch.disconnect();
    ok(changes === 0 && said(w) === why, what + ": nothing is rewritten each second (" + changes + " changes, " + said(w) + ")");
  };
  const qp = load("1", counter().fetch);
  await steps(qp, 3);
  qp.document.getElementById("log-pause").click();
  await quiet(qp, "paused", "Paused.");
  const qd = load("1", counter().fetch);
  qd.document.querySelector(".row-open").click();
  await quiet(qd, "Details open", "Paused while Details is open.");

  finished = true;
  if (fails) { console.log("admin-logs-js: " + fails + " failed"); process.exit(1); }
  finished = true;
  console.log("admin-logs-js: all passed");
})().catch((e) => { console.log("admin-logs-js: error " + e.stack); process.exit(1); });
NODE

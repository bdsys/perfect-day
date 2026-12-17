#!/usr/bin/env bash
# Tests for the admin Logs page's script (apps/api/app/admin/static/logs.js, tracker
# row 117) in jsdom: the refresh adds only new rows, flashed, and stops when paused or on
# older pages; ages fade; the side panel shows a line pretty and raw, as text only.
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
const ok = (cond, what) => { console.log((cond ? "  ok   " : "  FAIL ") + what); if (!cond) fails++; };

const row = (key, time, sev, msg, extra = "") => {
  const rec = JSON.stringify({ tag: "perfect-day/api", time, data: { service: "api", severity: sev, message: msg, stream: "stderr" } })
    .replace(/&/g, "&amp;").replace(/'/g, "&#39;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  return `<tr class="sev-${sev} age-0${extra}" data-key="${key}" data-time="${time}" data-record='${rec}'><td>t</td><td>api</td><td>${sev}</td><td class="log-message">${msg.replace(/</g, "&lt;")}</td><td><button type="button" class="row-open">Details</button></td></tr>`;
};
const T1 = "2026-12-17T10:00:00.123456+00:00", T2 = "2026-12-17T10:00:05+00:00";
const page = (live) => `<!doctype html><body>
<div id="log-live" data-live="${live}" data-query="severity=error&amp;since=24h" data-now="${T1}" hidden><button id="log-pause">Pause</button><span id="log-live-status"></span></div>
<table class="log-lines"><tbody id="log-rows">${row("k1", T1, "error", "first")}</tbody></table>
<aside id="log-panel" hidden><div class="log-panel-bar"><button data-tab="pretty" aria-pressed="true">Pretty</button><button data-tab="raw" aria-pressed="false">Raw</button><button id="log-copy">Copy</button><span id="log-copy-status"></span><a id="log-add-rule" href="/log-rules/new">Add</a><button id="log-close">Close</button></div><div id="log-panel-body"></div></aside>
</body>`;

function load(live, fetchImpl) {
  const dom = new JSDOM(page(live), { runScripts: "outside-only", url: "http://admin.test/logs" });
  const w = dom.window;
  w.fetch = fetchImpl;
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

  if (fails) { console.log("admin-logs-js: " + fails + " failed"); process.exit(1); }
  console.log("admin-logs-js: all passed");
})().catch((e) => { console.log("admin-logs-js: error " + e.stack); process.exit(1); });
NODE

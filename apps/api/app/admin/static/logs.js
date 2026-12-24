// The admin Logs page (tracker row 117): refreshes itself every 10 seconds (row 120: or
// 30 s, 1 min, 5 min, kept in this browser, with a bar filling to the next refresh), flashes new
// rows, fades each row's colour with its age, and opens a side panel with the line's
// fields (Pretty) and the whole stored record (Raw).
//
// A file, not inline: the admin CSP is default-src 'self'. Every value from a log line
// goes into the page as text (textContent), never as HTML. The rows the refresh adds
// come from the server's own template (/logs/rows), escaped like the page itself.
// Tested by scripts/tests/admin-logs-js.test.sh.
(function () {
  "use strict";

  // Row 120: how often the page refreshes, in seconds; kept per browser under STORE.
  var CHOICES = [10, 30, 60, 300];
  var STORE = "pd-admin-logs-every";
  var FLASH_MS = 4000;
  // Upper bounds of age-0 .. age-4, in minutes; older is age-5 (logs.py AGE_STEPS).
  var AGE_STEPS = [5, 30, 120, 360, 1440];
  var ADD_RULE_CHARS = 80;
  // Ask again for the last 5 minutes: a line can be stored after newer ones (a traceback
  // waits up to a second to be joined; Fluent Bit replays its buffer after an outage). Rows
  // already shown are skipped by their key.
  var OVERLAP_MS = 5 * 60000;
  // Most rows kept on a page left open; the oldest go, and Older starts after the last one
  // left. More than one refresh can add (200, logs.py LIVE_LIMIT).
  var MAX_ROWS = 500;

  var live, rows, panel, body, pauseButton, status, everySelect, bar;
  var every = 10; // seconds between refreshes
  var last = 0; // when the bar last started (ms): it counts real time, because a phone
  // asleep or a background tab runs no timers, and coming back must refresh if due
  var TIMEOUT_MS = 30000; // a refresh that hasn't answered by then is given up
  var paused = false;
  var started = false;
  var busy = false;
  var dropped = -Infinity; // time (ms) of the newest row dropped
  var current = null; // the record shown in the panel
  var tab = "pretty";

  function askFrom() {
    var first = rows && rows.querySelector("tr[data-time]");
    var newest = first ? first.getAttribute("data-time") : live.getAttribute("data-now");
    var t = Date.parse(newest);
    return isNaN(t) ? newest : new Date(t - OVERLAP_MS).toISOString();
  }

  // Puts a row where its time belongs (newest first).
  function place(tr) {
    var t = Date.parse(tr.getAttribute("data-time"));
    var existing = rows.querySelectorAll("tr[data-time]");
    for (var i = 0; i < existing.length; i++) {
      if (Date.parse(existing[i].getAttribute("data-time")) < t) {
        rows.insertBefore(tr, existing[i]);
        return;
      }
    }
    rows.appendChild(tr);
  }

  function ageClass(time, now) {
    var minutes = (now.getTime() - Date.parse(time)) / 60000;
    for (var i = 0; i < AGE_STEPS.length; i++) {
      if (minutes < AGE_STEPS[i]) return "age-" + i;
    }
    return "age-" + AGE_STEPS.length;
  }

  function updateAges(now) {
    if (!rows) return;
    var trs = rows.querySelectorAll("tr[data-time]");
    for (var i = 0; i < trs.length; i++) {
      var tr = trs[i];
      var want = ageClass(tr.getAttribute("data-time"), now);
      for (var a = 0; a <= AGE_STEPS.length; a++) tr.classList.remove("age-" + a);
      tr.classList.add(want);
    }
  }

  function addRows(html) {
    var template = document.createElement("template");
    template.innerHTML = html; // the server's escaped rows
    var have = {};
    var existing = rows.querySelectorAll("tr[data-key]");
    for (var i = 0; i < existing.length; i++) have[existing[i].getAttribute("data-key")] = true;
    var fresh = [];
    var incoming = template.content.querySelectorAll("tr[data-key]");
    for (var j = 0; j < incoming.length; j++) {
      if (have[incoming[j].getAttribute("data-key")]) continue;
      // The overlap sends rows dropped a moment ago again: they are under Older now.
      if (Date.parse(incoming[j].getAttribute("data-time")) <= dropped) continue;
      fresh.push(incoming[j]);
    }
    for (var k = 0; k < fresh.length; k++) {
      var tr = fresh[k];
      tr.classList.add("is-new");
      place(tr);
      setTimeout(
        (function (row) {
          return function () {
            row.classList.remove("is-new");
          };
        })(tr),
        FLASH_MS,
      );
    }
    if (fresh.length) {
      var table = rows.closest("table");
      if (table) table.hidden = false;
      var empty = document.getElementById("log-empty");
      if (empty) empty.hidden = true;
      trim();
    }
    return fresh.length;
  }

  // Drops the oldest rows past MAX_ROWS and points Older at them.
  function trim() {
    var trs = rows.querySelectorAll("tr[data-time]");
    if (trs.length <= MAX_ROWS) return;
    dropped = Date.parse(trs[MAX_ROWS].getAttribute("data-time"));
    for (var i = MAX_ROWS; i < trs.length; i++) trs[i].remove();
    var older = document.getElementById("log-older");
    if (!older) return;
    // Every name and value is escaped again, so nothing from the page is used as it is.
    var parts = [];
    var add = function (value, name) {
      parts.push(encodeURIComponent(name) + "=" + encodeURIComponent(value));
    };
    new window.URLSearchParams(live.getAttribute("data-query")).forEach(add);
    add(trs[MAX_ROWS - 1].getAttribute("data-time"), "before");
    older.querySelector("a").setAttribute("href", "/logs?" + parts.join("&"));
    older.hidden = false;
  }

  // Only when it changes: step() calls this every second while stopped, and rewriting the
  // same words can make a screen reader say them again.
  function setStatus(text) {
    if (status && status.textContent !== text) status.textContent = text;
  }

  function words(seconds) {
    if (seconds === 60) return "1 minute";
    if (seconds % 60 === 0) return seconds / 60 + " minutes";
    return seconds + " seconds";
  }

  function running() {
    return "Refreshing every " + words(every) + ".";
  }

  // Safari's private browsing (and a blocked site) refuses storage: then 10 s, not kept.
  function kept() {
    var value = null;
    try {
      value = parseInt(window.localStorage.getItem(STORE), 10);
    } catch (e) {
      value = null;
    }
    return CHOICES.indexOf(value) >= 0 ? value : 10;
  }

  function keep(seconds) {
    try {
      window.localStorage.setItem(STORE, String(seconds));
    } catch (e) {
      // not kept; this visit still uses it
    }
  }

  function isLive() {
    return !!live && live.getAttribute("data-live") === "1";
  }

  function restartBar() {
    last = Date.now();
    if (bar) {
      if (bar.max !== every) bar.max = every;
      if (bar.value !== 0) bar.value = 0;
    }
  }

  // The page's clock, once a second: fills the bar and refreshes when it is full. Stopped
  // (bar empty, and saying why) while paused or while a line's Details are open.
  function step() {
    if (!isLive()) return Promise.resolve();
    var why = paused ? "Paused." : panel && !panel.hidden ? "Paused while Details is open." : "";
    if (why) {
      restartBar();
      setStatus(why);
      return Promise.resolve();
    }
    var elapsed = Math.floor((Date.now() - last) / 1000);
    if (elapsed < 0) {
      // the device clock was set back: count from now
      restartBar();
      elapsed = 0;
    }
    if (bar) bar.value = Math.min(elapsed, every);
    if (elapsed < every) return Promise.resolve();
    restartBar();
    return tick();
  }

  // Back from Pause or Details: you've been away from the newest lines.
  function refreshNow() {
    if (!isLive()) return;
    restartBar();
    setStatus(running());
    tick();
  }

  function tick() {
    if (!live || live.getAttribute("data-live") !== "1" || paused || busy) {
      return Promise.resolve();
    }
    if (panel && !panel.hidden) return Promise.resolve();
    busy = true;
    // A request that never answers (the NUC stuck, the phone changing networks) would
    // otherwise hold `busy` for good while the bar kept filling.
    var abort = window.AbortController ? new window.AbortController() : null;
    var timer = abort ? window.setTimeout(function () { abort.abort(); }, TIMEOUT_MS) : 0;
    var url =
      "/logs/rows?" +
      live.getAttribute("data-query") +
      "&after=" +
      encodeURIComponent(askFrom());
    return window
      .fetch(url, {
        credentials: "same-origin",
        headers: { Accept: "text/html" },
        signal: abort ? abort.signal : undefined,
      })
      .then(function (r) {
        if (r.status === 204) return "";
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.text();
      })
      .then(function (html) {
        var added = html ? addRows(html) : 0;
        updateAges(new Date());
        setStatus(
          added
            ? added + " new line" + (added === 1 ? "" : "s") + ". " + running()
            : running(),
        );
      })
      .catch(function () {
        setStatus("Couldn't refresh; trying again in " + words(every) + ".");
      })
      .then(function () {
        if (timer) window.clearTimeout(timer);
        busy = false;
      });
  }

  // ---- the side panel ----------------------------------------------------------

  function el(tag, text, cls) {
    var node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  }

  function shown(value) {
    if (value !== null && typeof value === "object") return JSON.stringify(value, null, 2);
    return String(value);
  }

  function fieldList(obj) {
    var dl = el("dl", null, "log-fields");
    Object.keys(obj).forEach(function (key) {
      dl.appendChild(el("dt", key));
      dl.appendChild(el("dd", shown(obj[key])));
    });
    return dl;
  }

  function parsedMessage(message) {
    if (typeof message !== "string") return null;
    var start = message.indexOf("{");
    if (start < 0) return null;
    try {
      var parsed = JSON.parse(message.slice(start));
      return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : null;
    } catch (e) {
      return null;
    }
  }

  function render() {
    body.textContent = "";
    var tabs = panel.querySelectorAll("[data-tab]");
    for (var i = 0; i < tabs.length; i++) {
      tabs[i].setAttribute("aria-pressed", tabs[i].getAttribute("data-tab") === tab ? "true" : "false");
    }
    if (!current) return;
    if (tab === "raw") {
      body.appendChild(el("pre", JSON.stringify(current, null, 2), "log-raw"));
      return;
    }
    var data = current.data || {};
    body.appendChild(el("h2", "Line"));
    body.appendChild(el("pre", data.message || "", "log-raw"));
    var fields = { time: current.time, tag: current.tag };
    Object.keys(data).forEach(function (k) {
      if (k !== "message") fields[k] = data[k];
    });
    body.appendChild(el("h2", "Fields"));
    body.appendChild(fieldList(fields));
    var parsed = parsedMessage(data.message);
    if (parsed) {
      body.appendChild(el("h2", "In the line"));
      body.appendChild(fieldList(parsed));
    }
  }

  // The part of a line worth matching: its first line, without the timestamp most lines
  // start with (Docker's logfmt, Postgres, Celery), which would match that line only.
  function ruleText(message) {
    var s = String(message || "").split(/\r?\n/)[0];
    // Colour codes are part of the stored text, so a rule can't span them: take the
    // longest stretch between them (Garage: ": request failed").
    if (/\u001b\[/.test(s)) {
      return s.split(/\u001b\[[0-9;]*m/).reduce(function (best, part) {
        var t = part.trim();
        if (/^\d{4}-\d{2}-\d{2}/.test(t)) return best; // the timestamp
        return t.length > best.length ? t : best;
      }, "");
    }
    var logfmt = s.match(/(?:^|\s)msg="((?:[^"\\]|\\.)*)"/);
    if (/^time="/.test(s) && logfmt) return logfmt[1];
    s = s
      .replace(/^\[\d{4}-\d{2}-\d{2}[^\]]*\]\s*/, "")
      .replace(/^\d{4}-\d{2}-\d{2}[T ][\d:.,]+(?:Z|[+-]\d{2}:?\d{2})?(?: UTC)?\s*/, "")
      .replace(/^\[\d+\]\s*/, "");
    // The first line, spaces kept as they are: the rule must match the stored text.
    return s.split(/\r?\n/)[0].trim();
  }

  function addRuleHref(record) {
    var data = record.data || {};
    var start = ruleText(data.message).slice(0, ADD_RULE_CHARS);
    return (
      "/log-rules/new?service=" +
      encodeURIComponent(data.service || "") +
      "&contains=" +
      encodeURIComponent(start)
    );
  }

  function open(tr) {
    try {
      current = JSON.parse(tr.getAttribute("data-record") || "{}");
    } catch (e) {
      current = { error: "This line's record couldn't be read." };
    }
    var selected = rows.querySelectorAll("tr.is-selected");
    for (var i = 0; i < selected.length; i++) selected[i].classList.remove("is-selected");
    tr.classList.add("is-selected");
    document.getElementById("log-add-rule").setAttribute("href", addRuleHref(current));
    tab = "pretty";
    copyStatus("");
    panel.hidden = false;
    render();
  }

  function copyStatus(text) {
    var node = document.getElementById("log-copy-status");
    if (node) node.textContent = text;
  }

  // The clipboard API needs https; the panel is plain http on the home network. There,
  // select the raw record and try the old copy command, or ask for Ctrl+C.
  function copy() {
    if (!current) return;
    var textToCopy = JSON.stringify(current, null, 2);
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(textToCopy).then(
        function () { copyStatus("Copied."); },
        function () { copyStatus("Couldn't copy."); },
      );
      return;
    }
    tab = "raw";
    render();
    var pre = body.querySelector("pre");
    var range = document.createRange();
    range.selectNodeContents(pre);
    var selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    var copied = false;
    try {
      copied = document.execCommand("copy");
    } catch (e) {
      copied = false;
    }
    copyStatus(copied ? "Copied." : "Selected: press Ctrl+C (⌘C on a Mac) to copy.");
  }

  function close() {
    panel.hidden = true;
    current = null;
    var selected = rows ? rows.querySelectorAll("tr.is-selected") : [];
    for (var i = 0; i < selected.length; i++) selected[i].classList.remove("is-selected");
    if (!paused) refreshNow();
  }

  function start() {
    // Once only: a second start would add a second set of listeners (two Pause handlers
    // undo each other) and restart the clock.
    if (started) return;
    started = true;
    live = document.getElementById("log-live");
    rows = document.getElementById("log-rows");
    panel = document.getElementById("log-panel");
    body = document.getElementById("log-panel-body");
    pauseButton = document.getElementById("log-pause");
    status = document.getElementById("log-live-status");
    everySelect = document.getElementById("log-every");
    bar = document.getElementById("log-next");
    if (!live) return;

    every = kept();
    if (everySelect) {
      everySelect.value = String(every);
      everySelect.addEventListener("change", function () {
        var value = parseInt(everySelect.value, 10);
        if (CHOICES.indexOf(value) < 0) return;
        every = value;
        keep(value);
        restartBar();
        if (!paused) setStatus(running());
      });
    }
    restartBar();
    if (live.getAttribute("data-live") === "1" && rows) {
      live.hidden = false;
      updateAges(new Date());
      setStatus(running());
      window.setInterval(step, 1000);
      // Shown again (back to the tab, phone woken): refresh now if it's due.
      document.addEventListener("visibilitychange", function () {
        if (document.visibilityState === "visible") step();
      });
    }
    if (pauseButton) {
      pauseButton.addEventListener("click", function () {
        paused = !paused;
        pauseButton.textContent = paused ? "Resume" : "Pause";
        if (paused) {
          restartBar();
          setStatus("Paused.");
        } else {
          refreshNow();
        }
      });
    }
    if (rows && panel) {
      rows.addEventListener("click", function (event) {
        var target = event.target;
        if (target.closest("summary, a")) return; // folding a long line, following a link
        var tr = target.closest("tr[data-record]");
        if (tr) open(tr);
      });
      panel.addEventListener("click", function (event) {
        var button = event.target.closest("[data-tab]");
        if (button) {
          tab = button.getAttribute("data-tab");
          render();
        }
      });
      document.getElementById("log-close").addEventListener("click", close);
      document.getElementById("log-copy").addEventListener("click", copy);
      document.addEventListener("keydown", function (event) {
        if (event.key === "Escape" && !panel.hidden) close();
      });
    }
  }

  window.pdLogs = {
    tick: tick,
    updateAges: updateAges,
    step: step,
    every: function () {
      return every;
    },
  };
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();

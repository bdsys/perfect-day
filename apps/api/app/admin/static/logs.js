// The admin Logs page (tracker row 117): refreshes itself every 10 seconds, flashes new
// rows, fades each row's colour with its age, and opens a side panel with the line's
// fields (Pretty) and the whole stored record (Raw).
//
// A file, not inline: the admin CSP is default-src 'self'. Every value from a log line
// goes into the page as text (textContent), never as HTML. The rows the refresh adds
// come from the server's own template (/logs/rows), escaped like the page itself.
// Tested by scripts/tests/admin-logs-js.test.sh.
(function () {
  "use strict";

  var EVERY_MS = 10000;
  var FLASH_MS = 4000;
  // Upper bounds of age-0 .. age-4, in minutes; older is age-5 (logs.py AGE_STEPS).
  var AGE_STEPS = [5, 30, 120, 360, 1440];
  var ADD_RULE_CHARS = 80;
  // Ask again for the last 5 minutes: a line can be stored after newer ones (a traceback
  // waits a second to be joined; Fluent Bit replays its buffer after an outage). Rows
  // already shown are skipped by their key.
  var OVERLAP_MS = 5 * 60000;

  var live, rows, panel, body, pauseButton, status;
  var paused = false;
  var busy = false;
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
      if (!have[incoming[j].getAttribute("data-key")]) fresh.push(incoming[j]);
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
    }
    return fresh.length;
  }

  function setStatus(text) {
    if (status) status.textContent = text;
  }

  function tick() {
    if (!live || live.getAttribute("data-live") !== "1" || paused || busy) {
      return Promise.resolve();
    }
    if (panel && !panel.hidden) return Promise.resolve();
    busy = true;
    var url =
      "/logs/rows?" +
      live.getAttribute("data-query") +
      "&after=" +
      encodeURIComponent(askFrom());
    return window
      .fetch(url, { credentials: "same-origin", headers: { Accept: "text/html" } })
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
            ? added + " new line" + (added === 1 ? "" : "s") + ". Refreshing every 10 seconds."
            : "Refreshing every 10 seconds.",
        );
      })
      .catch(function () {
        setStatus("Couldn't refresh; trying again in 10 seconds.");
      })
      .then(function () {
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
  }

  function start() {
    live = document.getElementById("log-live");
    rows = document.getElementById("log-rows");
    panel = document.getElementById("log-panel");
    body = document.getElementById("log-panel-body");
    pauseButton = document.getElementById("log-pause");
    status = document.getElementById("log-live-status");
    if (!live) return;

    if (live.getAttribute("data-live") === "1" && rows) {
      live.hidden = false;
      updateAges(new Date());
      window.setInterval(tick, EVERY_MS);
    }
    if (pauseButton) {
      pauseButton.addEventListener("click", function () {
        paused = !paused;
        pauseButton.textContent = paused ? "Resume" : "Pause";
        setStatus(paused ? "Paused." : "Refreshing every 10 seconds.");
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

  window.pdLogs = { tick: tick, updateAges: updateAges };
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();

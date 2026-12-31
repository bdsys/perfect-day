-- Fluent Bit filter for Perfect Day's logs (tracker row 115).
--
-- Every record comes either from one of our containers (Docker's fluentd log driver:
-- container_name, source, log) or from the NUC's journal (systemd input: _TRANSPORT,
-- _SYSTEMD_UNIT, UNIT, PRIORITY, MESSAGE). This keeps only Perfect Day's lines, and
-- gives each one a `service` and a `severity` (critical, error, warning, info, debug)
-- read from the line itself. Everything else is dropped before it is stored: the NUC
-- is shared, and other services' logs must never reach our database.
--
-- Then it drops the lines Andrew chose not to keep (row 117): the admin panel's Log rules
-- page writes them to RULES_PATH, one rule a line, "service<TAB>severities<TAB>text"
-- (empty service or severities = any; text already lowered). The file is reread at most
-- every RULES_EVERY seconds; a missing or unreadable file drops nothing by rules, and a
-- line that isn't three fields, or text under 3 characters, is ignored.
--
-- Tested by scripts/nuc/tests/fluent-bit-filter.test.sh.

local RULES_PATH = os.getenv("PD_LOG_RULES") or "/fluent-bit/rules/rules.tsv"
local RULES_EVERY = tonumber(os.getenv("PD_LOG_RULES_EVERY") or "") or 60
local rules = {}
local rules_read_at = nil

local function load_rules()
  local f = io.open(RULES_PATH, "r")
  if f == nil then return {} end
  local out = {}
  for line in f:lines() do
    line = string.gsub(line, "\r$", "")
    if string.sub(line, 1, 1) ~= "#" then
      local svc, sevs, text = string.match(line, "^([^\t]*)\t([^\t]*)\t(.*)$")
      if text ~= nil and #text >= 3 then
        local set = nil
        if sevs ~= "" then
          set = {}
          for s in string.gmatch(sevs, "[^,]+") do set[s] = true end
        end
        out[#out + 1] = { service = svc, severities = set, text = text }
      end
    end
  end
  f:close()
  return out
end

local function current_rules()
  local now = os.time()
  if rules_read_at == nil or now - rules_read_at >= RULES_EVERY then
    local ok, loaded = pcall(load_rules)
    rules = ok and loaded or {}
    rules_read_at = now
  end
  return rules
end

local function dropped_by_rule(service, severity, msg)
  local list = current_rules()
  if #list == 0 then return false end
  local lower = string.lower(msg)
  for _, r in ipairs(list) do
    if (r.service == "" or r.service == service)
        and (r.severities == nil or r.severities[severity])
        and string.find(lower, r.text, 1, true) then
      return true
    end
  end
  return false
end

-- Our compose services: container names are /perfect-day-<service>-<n>.
local SERVICES = {
  api = true, worker = true, beat = true, web = true, admin = true, edge = true,
  postgres = true, redis = true, garage = true, ["cloudflare-ddns"] = true,
  crowdsec = true,
}

-- The NUC's own units that are Perfect Day's (scripts/nuc/). Every line is kept.
local OUR_UNITS = {
  ["perfect-day.service"] = true,
  ["perfect-day-backup.service"] = true,
  ["perfect-day-llm-gateway-attach.service"] = true,
  ["perfect-day-watchdog-module.service"] = true,
}

-- Docker and containerd run every container on the box: only their warnings and worse
-- are kept, so routine lines about other services' containers are not.
local ENGINE_UNITS = { ["docker.service"] = true, ["containerd.service"] = true }

local WORDS = {
  critical = "critical", crit = "critical", fatal = "critical", panic = "critical",
  alert = "critical", emerg = "critical", emergency = "critical",
  error = "error", err = "error", exception = "error",
  warning = "warning", warn = "warning",
  info = "info", notice = "info", log = "info", statement = "info", detail = "info",
  hint = "info", context = "info", verbose = "info",
  debug = "debug", trace = "debug",
}

local function word(w)
  if w == nil then return nil end
  w = string.lower(w)
  if string.sub(w, 1, 5) == "debug" then return "debug" end -- Postgres DEBUG1..5
  return WORDS[w]
end

-- journald PRIORITY: 0-2 critical, 3 error, 4 warning, 5-6 info, 7 debug.
local function from_priority(p)
  local n = tonumber(p)
  if n == nil then return "info" end
  if n <= 2 then return "critical" end
  if n == 3 then return "error" end
  if n == 4 then return "warning" end
  if n == 7 then return "debug" end
  return "info"
end

local RANK = { debug = 0, info = 1, warning = 2, error = 3, critical = 4 }

local function worse(a, b)
  if RANK[b] > RANK[a] then return b end
  return a
end

local REDIS = { ["#"] = "warning", ["*"] = "info", ["-"] = "info", ["."] = "debug" }

local function json_level(s)
  return word(string.match(s, '"level"%s*:%s*"(%a+)"'))
end

-- The severity of a container line, from the line itself. A line with no level we
-- recognise is info, whatever stream it came on: uvicorn and others write ordinary
-- lines to stderr.
local function container_severity(msg)
  local s = string.gsub(msg, "\27%[[%d;]*m", "") -- Garage colours its output
  s = string.gsub(s, "^%s+", "")

  -- Celery: "[time: LEVEL/Process] rest". Celery prints our JSON lines under its own
  -- WARNING, so the JSON's level wins when there is one.
  local clevel, rest = string.match(s, "^%[[^%]]-: (%u+)/[^%]]*%]%s*(.*)$")
  if clevel ~= nil then
    return json_level(rest) or word(clevel) or "info"
  end
  if string.sub(s, 1, 1) == "{" then
    local j = json_level(s) -- our structlog lines; Caddy
    if j ~= nil then return j end
  end
  local pg = string.match(s, "^%d%d%d%d%-%d%d%-%d%d [%d:%.]+ %a+ %[%d+%] (%u+%d*):")
  if pg ~= nil then return word(pg) or "info" end
  local rd = string.match(s, "^%d+:%a %d+ %a+ %d+ [%d:%.]+ ([#%*%-%.]) ")
  if rd ~= nil then return REDIS[rd] end
  local gl = string.match(s, "^%d%d%d%d%-%d%d%-%d%dT[%d:%.]+Z%s+(%u+)%s")
  if gl ~= nil then return word(gl) or "info" end
  -- logfmt, as dockerd and containerd write: time="..." level=warning msg="..."
  local lf = string.match(s, "^time=\"[^\"]*\" level=(%a+)")
  if lf ~= nil then return word(lf) or "info" end
  local uv = string.match(s, "^(%u+):%s")
  if uv ~= nil and word(uv) ~= nil then return word(uv) end
  if string.find(s, "^Traceback %(most recent call last%)") then return "error" end
  if string.find(s, "^⨯") then return "error" end -- Next.js errors
  return "info"
end

local function strip_newline(s)
  return (string.gsub(s or "", "[\r\n]+$", ""))
end

function pd_filter(tag, timestamp, record)
  local cname = record["container_name"]
  if cname ~= nil then
    local svc = string.match(cname, "^/?perfect%-day%-(.-)%-%d+$")
    if svc == nil or not SERVICES[svc] then return -1, timestamp, record end
    local msg = strip_newline(record["log"])
    local sev = container_severity(msg)
    if svc == "crowdsec" then
      -- Its own housekeeping calls, several a minute (row 161).
      if string.find(msg, "module=lapi", 1, true) and sev == "info" then
        return -1, timestamp, record
      end
      -- A visitor sent broken JSON: nothing is wrong with CrowdSec.
      if string.find(msg, 'msg="Failed to process request body"', 1, true) then sev = "info" end
    end
    if dropped_by_rule(svc, sev, msg) then return -1, timestamp, record end
    return 2, timestamp, {
      service = svc,
      severity = sev,
      message = msg,
      stream = record["source"],
    }
  end

  -- journald stores most lines at PRIORITY 6 whatever they say: dockerd writes
  -- level=warning in the text, our scripts write "ERROR: ..." to stderr. The worse of
  -- the two counts.
  local msg = strip_newline(record["MESSAGE"])
  local sev = worse(from_priority(record["PRIORITY"]), container_severity(msg))
  local unit = record["_SYSTEMD_UNIT"]
  local named = record["UNIT"] -- systemd's own lines about a unit
  local service
  if record["_TRANSPORT"] == "kernel" then
    service = "nuc:kernel"
  elseif unit ~= nil and OUR_UNITS[unit] then
    service = "nuc:" .. unit
  elseif named ~= nil and OUR_UNITS[named] then
    service = "nuc:" .. named
  elseif unit ~= nil and ENGINE_UNITS[unit] then
    if RANK[sev] < RANK["warning"] then
      return -1, timestamp, record
    end
    service = "nuc:" .. unit
  else
    return -1, timestamp, record
  end
  if dropped_by_rule(service, sev, msg) then return -1, timestamp, record end
  return 2, timestamp, {
    service = service,
    severity = sev,
    message = msg,
  }
end

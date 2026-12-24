#!/usr/bin/env bash
# Tests the collector's privacy filter (deploy/telemetry/config.alloy, tracker row 81):
# the second layer behind the apps' own scrubbers. Runs the pinned Alloy image with the
# production config, its exporter pointed at a capture server instead of Grafana Cloud
# (JSON instead of protobuf, so the test can read it) and the metrics sources off. Posts
# spans and a metric that carry every forbidden attribute, link secrets, SQL literals and
# an exception message, then reads what would have left the house.
# Usage: bash scripts/nuc/tests/telemetry-filter.test.sh
# run-alone: waits on real seconds (up to 30 s for Alloy to load, 20 s for its batch to reach the capture server); heavy Docker load beside it can miss those deadlines.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${HERE}/../../.." && pwd)"
FIX="${HERE}/fixtures/telemetry"
CONFIG="${ROOT}/deploy/telemetry/config.alloy"
PY_IMAGE="python:3.12-alpine"
# The image docker-compose.nuc.yml runs; the test fails if they differ.
IMAGE="$(grep -oE 'grafana/alloy:[^ "]+@sha256:[0-9a-f]{64}' "${ROOT}/docker-compose.nuc.yml" | head -1 || true)"
WORK="$(mktemp -d)"
NET="pd-teltest-$$"
CAPTURE="pd-teltest-$$-capture"
ALLOY="pd-teltest-$$-alloy"
cleanup() {
    docker rm -f "${CAPTURE}" "${ALLOY}" >/dev/null 2>&1 || true
    docker network rm "${NET}" >/dev/null 2>&1 || true
    rm -rf "${WORK}"
}
trap cleanup EXIT
FAILS=0
ok() { echo "  ok   $1"; }
fail() { echo "  FAIL $1"; FAILS=$((FAILS + 1)); }

[ -n "${IMAGE}" ] || { echo "telemetry-filter: no digest-pinned grafana/alloy image in docker-compose.nuc.yml"; exit 1; }
[ -f "${CONFIG}" ] || { echo "telemetry-filter: deploy/telemetry/config.alloy missing"; exit 1; }

# Pull first: on a machine without the image (CI), `docker run` prints its download
# progress, which must not end up in the formatter's output below.
# Only if it is missing: the digest pins it, and a pull needs the registry and, on WSL, a
# sign-in helper on the Windows side that times out while other tests load the PC.
docker image inspect "${IMAGE}" >/dev/null 2>&1 || docker pull -q "${IMAGE}" >/dev/null \
    || { echo "telemetry-filter: cannot pull ${IMAGE}"; exit 1; }

# `alloy fmt` must leave the config as it is. Only its standard output is compared.
if docker run --rm -v "${CONFIG}:/c/config.alloy:ro" "${IMAGE}" fmt /c/config.alloy \
        > "${WORK}/fmt" 2> "${WORK}/fmt.err" \
    && diff -q "${WORK}/fmt" "${CONFIG}" >/dev/null; then
    ok "config.alloy is formatted (alloy fmt)"
else
    fail "config.alloy is not formatted: run alloy fmt"
    diff "${CONFIG}" "${WORK}/fmt" | head -20 || true; head -5 "${WORK}/fmt.err" || true
fi

# PostgreSQL: an explicit collector list (without one, the defaults include it) that leaves
# out stat_user_tables, whose per-table live row counts say how many accounts there are.
# An unknown name stops Alloy loading the config, which the readiness check below catches.
PG_COLLECTORS="$(python3 - "${CONFIG}" <<'PY'
import re, sys
m = re.search(r'prometheus\.exporter\.postgres "postgres" \{.*?enabled_collectors\s*=\s*\[(.*?)\]', open(sys.argv[1]).read(), re.S)
print(" ".join(re.findall(r'"([a-z_]+)"', m.group(1))) if m else "")
PY
)"
if [ -n "${PG_COLLECTORS}" ] && ! grep -qw stat_user_tables <<<"${PG_COLLECTORS}" \
    && grep -qw database <<<"${PG_COLLECTORS}" && grep -qw locks <<<"${PG_COLLECTORS}" \
    && grep -qw stat_bgwriter <<<"${PG_COLLECTORS}"; then
    ok "PostgreSQL: no per-table row counts (stat_user_tables off); size, locks, bgwriter kept"
else
    fail "PostgreSQL collectors: '${PG_COLLECTORS}'"
fi

touch "${WORK}/captured.jsonl"; chmod 666 "${WORK}/captured.jsonl"
docker network create "${NET}" >/dev/null
docker run -d --name "${CAPTURE}" --network "${NET}" --network-alias capture \
    -v "${FIX}/capture.py:/capture.py:ro" -v "${WORK}:/out" \
    "${PY_IMAGE}" python /capture.py 8080 /out/captured.jsonl >/dev/null
# Same command, config path and host mounts as the compose service; the metrics sources
# match no job.
ALLOY_ARGS="$(python3 -c 'import sys, yaml; print(" ".join(yaml.safe_load(open(sys.argv[1]))["services"]["telemetry"]["command"]))' \
    "${ROOT}/docker-compose.nuc.yml")"
# Unprivileged as in docker-compose.nuc.yml (compose-nuc.test.sh checks the service has
# these): the alloy user, no capabilities, a read-only root and its state in memory.
CRASH_TMPFS=()
[ -d /var/crash ] && CRASH_TMPFS=(--tmpfs /host/root/var/crash:size=1m,mode=0755)
docker run -d --name "${ALLOY}" --network "${NET}" \
    --user 473:473 --cap-drop ALL --security-opt no-new-privileges:true --read-only \
    --tmpfs /var/lib/alloy/data:uid=473,gid=473,mode=0700,size=64m --tmpfs /tmp:size=16m "${CRASH_TMPFS[@]}" \
    -p 127.0.0.1::4318 -p 127.0.0.1::12345 \
    -e GRAFANA_OTLP_ENDPOINT=http://capture:8080 \
    -e GRAFANA_INSTANCE_ID=123456 -e GRAFANA_OTLP_TOKEN=test-token \
    -e PD_MONITOR_PASSWORD=x -e PD_TELEMETRY_ENCODING=json -e PD_TELEMETRY_SOURCES=none \
    -v "${CONFIG}:/etc/alloy/config.alloy:ro" \
    -v /proc:/host/proc:ro -v /sys:/host/sys:ro -v /:/host/root:ro \
    "${IMAGE}" ${ALLOY_ARGS} >/dev/null

OTLP="$(docker port "${ALLOY}" 4318/tcp | head -1)"
UI="$(docker port "${ALLOY}" 12345/tcp | head -1)"
ready=no
for _ in $(seq 1 30); do
    if curl -sf "http://${UI}/-/ready" >/dev/null 2>&1; then ready=yes; break; fi
    sleep 1
done
if [ "${ready}" = yes ]; then ok "Alloy loads the config and reports ready"; else
    fail "Alloy never became ready"; docker logs "${ALLOY}" 2>&1 | tail -30; exit 1
fi

# Alloy's own server keeps health and drops the debugging extras. Without pprof its paths
# fall through to the web UI's page, so look for a profile rather than a status code.
curl -s -o "${WORK}/pprof" "http://${UI}/debug/pprof/goroutine?debug=1" || true
if grep -q 'goroutine profile:' "${WORK}/pprof"; then
    fail "Alloy serves pprof profiles"
else
    ok "Alloy serves no pprof profiles"
fi
code="$(curl -s -o /dev/null -w '%{http_code}' "http://${UI}/-/support")"
if [ "${code}" = 403 ]; then ok "Alloy refuses the support bundle"; else fail "Alloy's support bundle answered ${code}"; fi

post() { # post <path> <file>: the OTLP receiver must accept it
    local code
    code="$(curl -s -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' \
        --data-binary @"$2" "http://${OTLP}$1")"
    if [ "${code}" = 200 ]; then ok "receiver accepts $1"; else fail "receiver answered ${code} on $1"; fi
}
post /v1/traces "${FIX}/spans.json"
cat > "${WORK}/metrics.json" <<'JSON'
{"resourceMetrics": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "api"}}]},
 "scopeMetrics": [{"scope": {"name": "fixture", "version": "Ivy 2", "attributes": [{"key": "who", "value": {"stringValue": "someone@example.com"}}]}, "metrics": [{"name": "http.server.request.duration", "unit": "s",
  "gauge": {"dataPoints": [{"timeUnixNano": "1797466428000000000", "asDouble": 0.5, "attributes": [
   {"key": "http.route", "value": {"stringValue": "/v1/diaries/{diary_id}"}},
   {"key": "server.address", "value": {"stringValue": "192.168.1.21"}},
   {"key": "server.port", "value": {"intValue": "8000"}},
   {"key": "client.address", "value": {"stringValue": "198.51.100.7"}},
   {"key": "url.full", "value": {"stringValue": "https://x/p/S3CRET"}}]}]}},
  {"name": "http.client.request.duration", "unit": "s",
  "gauge": {"dataPoints": [{"timeUnixNano": "1797466428000000000", "asDouble": 0.2, "attributes": [
   {"key": "server.address", "value": {"stringValue": "www.googleapis.com"}}]}]}},
  {"name": "http.server.request.body.size", "gauge": {"dataPoints": [{"timeUnixNano": "1797466428000000000", "asDouble": 1}]}},
  {"name": "http.server.response.body.size", "gauge": {"dataPoints": [{"timeUnixNano": "1797466428000000000", "asDouble": 1}]}},
  {"name": "table_get_request_duration", "gauge": {"dataPoints": [{"timeUnixNano": "1797466428000000000", "asDouble": 1}]}},
  {"name": "rpc_duration", "gauge": {"dataPoints": [{"timeUnixNano": "1797466428000000000", "asDouble": 1}]}},
  {"name": "block_bytes_read", "gauge": {"dataPoints": [{"timeUnixNano": "1797466428000000000", "asDouble": 1}]}},
  {"name": "api_admin_request_duration", "gauge": {"dataPoints": [{"timeUnixNano": "1797466428000000000", "asDouble": 1}]}},
  {"name": "redis_commands_latencies_usec", "gauge": {"dataPoints": [{"timeUnixNano": "1797466428000000000", "asDouble": 1}]}},
  {"name": "redis_latency_percentiles_usec", "gauge": {"dataPoints": [{"timeUnixNano": "1797466428000000000", "asDouble": 1}]}},
  {"name": "caddy_http_request_size_bytes", "gauge": {"dataPoints": [{"timeUnixNano": "1797466428000000000", "asDouble": 1}]}},
  {"name": "caddy_http_response_size_bytes", "gauge": {"dataPoints": [{"timeUnixNano": "1797466428000000000", "asDouble": 1}]}},
  {"name": "caddy_http_response_duration_seconds", "gauge": {"dataPoints": [{"timeUnixNano": "1797466428000000000", "asDouble": 1}]}},
  {"name": "pg_statio_user_tables_heap_blocks_hit", "gauge": {"dataPoints": [{"timeUnixNano": "1797466428000000000", "asDouble": 1}]}},
  {"name": "caddy_http_request_duration_seconds", "gauge": {"dataPoints": [{"timeUnixNano": "1797466428000000000", "asDouble": 1}]}}]}]}]}
JSON
post /v1/metrics "${WORK}/metrics.json"

for _ in $(seq 1 20); do
    [ "$(grep -c '"/v1/traces"' "${WORK}/captured.jsonl" || true)" -ge 1 ] \
        && [ "$(grep -c '"/v1/metrics"' "${WORK}/captured.jsonl" || true)" -ge 1 ] && break
    sleep 1
done

# One exported request per line, each checked to be OTLP JSON: a body the test can't read
# would pass every "never exported" check below.
if python3 - "${WORK}/captured.jsonl" > "${WORK}/bodies" <<'PY'
import json, sys
for line in open(sys.argv[1]):
    body = json.loads(line)["body"]
    json.loads(body)
    print(body)
PY
then ok "exported bodies are readable OTLP JSON"; else fail "exported bodies unreadable"; exit 1; fi
if grep -q '"/v1/traces"' "${WORK}/captured.jsonl"; then ok "spans reach the exporter"; else
    fail "no spans exported"; docker logs "${ALLOY}" 2>&1 | tail -30; exit 1
fi
if grep -q '"/v1/metrics"' "${WORK}/captured.jsonl"; then ok "metrics reach the exporter"; else fail "no metrics exported"; fi
expected_auth="Basic $(printf '123456:test-token' | base64)"
if python3 -c 'import json,sys; sys.exit(0 if all(json.loads(l)["auth"] == sys.argv[2] for l in open(sys.argv[1])) else 1)' \
    "${WORK}/captured.jsonl" "${expected_auth}"; then
    ok "every request carries the instance ID and token (basic auth)"
else
    fail "basic auth missing or wrong"
fi

# Never exported: the marker in every secret value, SQL literals, query strings, the
# exception message, and every attribute on the delete list.
for s in S3CRET 'Zoo trip' '?y=1' 'key=' abc123SECRETX someone@example 'someone%40example' 'user:pw' \
    198.51.100 192.0.2.4 192.168.1.2 203.0.113.9 9f1c2d3e-4b5a 0123456789abcdef0123456789abcdef '/12345/' 'Traceback' \
    Ivy IVYCMD evil.example; do
    if grep -qF -- "${s}" "${WORK}/bodies"; then fail "exported: ${s}"; else ok "never exported: ${s}"; fi
done
for k in url.full url.path url.query url.scheme http.url http.target http.user_agent user_agent.original \
    client.address net.peer.ip network.peer.address net.sock.peer.addr http.client_ip http.request.header.cookie http.response.header.set_cookie \
    enduser.id exception.message exception.stacktrace exception.escaped celery.args celery.kwargs \
    aws.s3.key process.command_args process.command_line; do
    if grep -qF -- "\"${k}\"" "${WORK}/bodies"; then fail "attribute exported: ${k}"; else ok "attribute removed: ${k}"; fi
done

# Kept, and rewritten the way the apps' own scrubbers do it.
python3 - "${WORK}/bodies" <<'PY' || FAILS=$((FAILS + 1))
import json, sys

spans, points, scopes, resources = [], [], {}, []
for line in open(sys.argv[1]):
    doc = json.loads(line)
    for rs in doc.get("resourceSpans", []):
        res = {a["key"] for a in rs["resource"].get("attributes", [])}
        for ss in rs["scopeSpans"]:
            for sp in ss["spans"]:
                spans.append((res, sp))
                scopes[sp["name"]] = (ss.get("scope", {}), ss.get("schemaUrl", ""))
    for rs in doc.get("resourceSpans", []):
        resources.append({a["key"]: a["value"] for a in rs["resource"].get("attributes", [])})
    for rm in doc.get("resourceMetrics", []):
        resources.append({a["key"]: a["value"] for a in rm["resource"].get("attributes", [])})
        for sm in rm["scopeMetrics"]:
            scopes["metrics"] = (sm.get("scope", {}), sm.get("schemaUrl", ""))
            for m in sm["metrics"]:
                for p in m.get("gauge", {}).get("dataPoints", []):
                    points.append((m["name"], {a["key"]: a["value"] for a in p.get("attributes", [])}))

fails = 0
def check(desc, cond):
    global fails
    print(("  ok   " if cond else "  FAIL ") + desc)
    fails += 0 if cond else 1

def attrs(sp):
    return {a["key"]: next(iter(a["value"].values())) for a in sp.get("attributes", [])}

names = sorted(sp["name"] for _, sp in spans)
expected = sorted([
    "GET /p/{token}/x", "SELECT perfectday", "SELECT perfectday", "GET", "find",
    "GET /Invite/{token}", "GET /v1/diaries/{id}/entries/{id}/{id}/{id}", "GET /v1/diaries/{id}",
    "GET /unsubscribe/{token}/x", "fetch GET api.example.com", "connect",
    "GET /restore/{token}", "GET /p/{token}", "SELECT x", "redis cmd",
])
check(f"span names are scrubbed: {names}", names == expected)
by_name = {}
for res, sp in spans:
    by_name.setdefault(sp["name"], []).append((res, sp))

res, first = by_name["GET /p/{token}/x"][0]
a = attrs(first)
check("http.route kept", a.get("http.route") == "/p/{token}/x")
check("method and status kept", a.get("http.request.method") == "GET" and a.get("http.response.status_code") in ("500", 500))
check("status code kept, description dropped", first.get("status", {}).get("code") == 2 and not first["status"].get("message"))
events = first.get("events", [])
check("exception event keeps exception.type only",
      len(events) == 1 and events[0]["name"] == "exception" and attrs(events[0]) == {"exception.type": "ValueError"})
check("resource keeps service.name and service.version", {"service.name", "service.version"} <= res)
check(f"a server span loses the address it was asked on: {sorted(a)}", not {"server.address", "server.port"} & set(a))
out = attrs(by_name["fetch GET api.example.com"][0][1])
check(f"an outbound span keeps its host: {out}", out.get("server.address") == "api.example.com" and "server.port" in out)
conn = by_name.get("connect", [])
check("a SQL span without a statement is exported (SQLAlchemy connect)",
      len(conn) == 1 and attrs(conn[0][1]).get("db.system") == "postgresql")

sql = [attrs(sp) for _, sp in by_name["SELECT perfectday"]]
statements = sorted(v for a in sql for k, v in a.items() if k in ("db.statement", "db.query.text"))
check(f"SQL literals become ? and fail closed: {statements}", statements == sorted([
    "SELECT * FROM entries WHERE title = ? AND id = ? AND x IN (?)",
    "UPDATE entries SET body = ? WHERE id = ?",
    "SELECT",
]))
check("Redis keeps the command only", attrs(by_name["GET"][0][1]).get("db.statement") == "GET")
check("unknown database: statement dropped", "db.statement" not in attrs(by_name["find"][0][1]))
check("SQL that fails closed keeps a leading word only if it is a SQL command",
      attrs(by_name["SELECT x"][0][1]).get("db.statement") == "")
check("Redis: an unknown first word is dropped", "db.statement" not in attrs(by_name["redis cmd"][0][1]))

def scope_of(key):
    sc, schema = scopes[key]
    return {k: sc.get(k) for k in ("name", "version") if sc.get(k)}, bool(sc.get("attributes")), schema
check(f"a library's scope keeps name and version, no attributes: {scope_of('connect')}",
      scope_of("connect") == ({"name": "opentelemetry.instrumentation.fastapi", "version": "0.59b0"}, False, ""))
check(f"an unknown span scope becomes 'other': {scope_of('SELECT x')}", scope_of("SELECT x") == ({"name": "other"}, False, ""))
check(f"an unknown metric scope becomes 'other': {scope_of('metrics')}", scope_of("metrics") == ({"name": "other"}, False, ""))
inv = attrs(by_name["GET /Invite/{token}"][0][1])
check(f"route-like attributes scrubbed: {inv}", inv.get("http.route") == "/Invite/{token}" and inv.get("next.route") == "/invite/{token}")
uns = attrs(by_name["GET /unsubscribe/{token}/x"][0][1])
check(f"next.span_name scrubbed: {uns}", uns.get("next.span_name") == "render /unsubscribe/{token}")

check(f"metric data points: server keeps http.route only, client keeps its host: {points}", sorted(points, key=lambda p: p[0]) == [
    ("caddy_http_request_duration_seconds", {}),
    ("http.client.request.duration", {"server.address": {"stringValue": "www.googleapis.com"}}),
    ("http.server.request.duration", {"http.route": {"stringValue": "/v1/diaries/{diary_id}"}}),
])
# Unused metric families are dropped before export (room under the free tier's 10,000
# series; design 2026-12-23 § 1). Every point name above is the whole exported set.
dropped = ['http.server.request.body.size', 'http.server.response.body.size', 'table_get_request_duration', 'rpc_duration', 'block_bytes_read', 'api_admin_request_duration', 'redis_commands_latencies_usec', 'redis_latency_percentiles_usec', 'caddy_http_request_size_bytes', 'caddy_http_response_size_bytes', 'caddy_http_response_duration_seconds', 'pg_statio_user_tables_heap_blocks_hit']
check(f"unused metric families never leave: {sorted({n for n, _ in points} & set(dropped))}",
      not {n for n, _ in points} & set(dropped))
# One host id on everything, so Application Observability counts the NUC once.
check(f"every resource carries grafana.host.id pd-nuc-1 ({len(resources)} resources)",
      resources and all(r.get("grafana.host.id") == {"stringValue": "pd-nuc-1"} for r in resources))
sys.exit(1 if fails else 0)
PY

if [ "${FAILS}" -gt 0 ]; then echo "telemetry-filter: ${FAILS} failed"; exit 1; fi
echo "telemetry-filter: all passed"

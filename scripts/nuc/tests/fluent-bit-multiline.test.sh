#!/usr/bin/env bash
# Tests that a Python traceback reaches the logs database as one entry (tracker row 117):
# runs the production Fluent Bit config (deploy/fluent-bit/fluent-bit.yaml) with its
# inputs and outputs swapped for a forward input and stdout, and a real Python container
# logging through Docker's fluentd driver, as on the NUC.
# run-alone: Fluent Bit ends an entry after 1 s without lines; a stall splits a traceback.
# Usage: bash scripts/nuc/tests/fluent-bit-multiline.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${HERE}/../../.." && pwd)"
IMAGE="cr.fluentbit.io/fluent/fluent-bit:5.2.2@sha256:eea52a2acac36efb36a1c19b14adce3b739ac2fe75aaa1a2cb6947a314db4caa"
PY_IMAGE="python:3.12-alpine"
WORK="$(mktemp -d)"
FB="fb-multiline-test-$$"
APP="perfect-day-api-$$"
PORT=$((24300 + RANDOM % 500))
cleanup() { docker rm -f "${FB}" "${APP}" >/dev/null 2>&1 || true; rm -rf "${WORK}"; }
trap cleanup EXIT

python3 - "${ROOT}/deploy/fluent-bit/fluent-bit.yaml" "${WORK}/test.yaml" <<'PY'
import sys, yaml
cfg = yaml.safe_load(open(sys.argv[1]))
cfg["service"].pop("storage.path", None)
cfg["service"]["log_level"] = "warn"
cfg["pipeline"]["inputs"] = [{"name": "forward", "listen": "0.0.0.0", "port": 24224}]
cfg["pipeline"]["outputs"] = [{"name": "stdout", "match": "*", "format": "json_lines"}]
for f in cfg["pipeline"]["filters"]:
    f.pop("emitter_storage.type", None)
yaml.safe_dump(cfg, open(sys.argv[2], "w"), sort_keys=False)
PY

docker run -d --name "${FB}" -p "127.0.0.1:${PORT}:24224" \
    -v "${WORK}/test.yaml:/fluent-bit/etc/fluent-bit.yaml:ro" \
    -v "${ROOT}/deploy/fluent-bit/perfect-day.lua:/fluent-bit/etc/perfect-day.lua:ro" \
    "${IMAGE}" -c /fluent-bit/etc/fluent-bit.yaml >/dev/null
sleep 3

docker run --name "${APP}" --log-driver fluentd \
    --log-opt "fluentd-address=127.0.0.1:${PORT}" --log-opt "tag=perfect-day/{{.Name}}" \
    "${PY_IMAGE}" python -c '
import json, logging, sys, time
logging.basicConfig()
print(json.dumps({"level": "info", "event": "before"}), flush=True)
def f(): raise ValueError("THE-REAL-ERROR")
def g():
    try: f()
    except Exception as e: raise KeyError("second") from e
try: g()
except Exception: logging.exception("boom")
sys.stderr.write("INFO:     172.18.0.5 - \"GET /readyz HTTP/1.1\" 200 OK\n"); sys.stderr.flush()
class ConnectTimeout(Exception): pass
time.sleep(2)
try: raise ConnectTimeout("no answer")
except Exception: logging.exception("second boom")
time.sleep(2)
print(json.dumps({"level": "info", "event": "after"}), flush=True)
' >/dev/null 2>&1 || true
sleep 5

docker logs "${FB}" 2>/dev/null | grep '^{' > "${WORK}/out" || true
python3 - "${WORK}/out" <<'PY'
import json, sys
recs = [json.loads(l) for l in open(sys.argv[1])]
msgs = [(r.get("severity"), r.get("message", "")) for r in recs]
fails = []
def check(ok, what):
    print(("  ok   " if ok else "  FAIL ") + what)
    if not ok: fails.append(what)

tb = [m for s, m in msgs if m.startswith("Traceback")]
check(len(tb) == 2, f"two traceback entries (got {len(tb)})")
if tb:
    first = tb[0]
    check("ValueError: THE-REAL-ERROR" in first and "The above exception" in first
          and first.rstrip().endswith("KeyError: 'second'"),
          "the chained traceback is one entry, ending with the final exception")
if len(tb) > 1:
    check(tb[1].rstrip().endswith("ConnectTimeout: no answer"),
          "an exception name without Error in it still ends its entry")
check(all(s == "error" for s, m in msgs if m.startswith("Traceback")), "tracebacks are errors")
check(not any(m.startswith("KeyError") or m.startswith("ConnectTimeout") for s, m in msgs),
      "no final exception line left on its own")
check(("info", '{"level": "info", "event": "before"}') in msgs, "the line before is untouched")
check(("info", '{"level": "info", "event": "after"}') in msgs, "the line after is untouched")
check(any(m.startswith("INFO:     172.18.0.5") and s == "info" for s, m in msgs),
      "the uvicorn line after the traceback is its own info entry")
check(any(m == "ERROR:root:boom" for s, m in msgs), "the logging line before the traceback stays")
if fails:
    print("fluent-bit-multiline: %d failed" % len(fails))
    for s, m in msgs: print("   ", s, repr(m)[:160])
    sys.exit(1)
print("fluent-bit-multiline: all passed")
PY

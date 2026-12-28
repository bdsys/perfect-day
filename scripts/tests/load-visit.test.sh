#!/usr/bin/env bash
# scripts/load/visit.js, the load test's k6 script (tracker row 135 item 6). `k6 inspect` runs
# the script's setup code and prints its options without sending a single request, so this
# checks the ramp and the refusals without loading anything.
set -u
cd "$(dirname "$(readlink -f "$0")")/../.."
IMAGE="grafana/k6:2.4.0"  # the same version as run.py's K6_VERSION and visit.js's header
pass=0; fail=0
ok()  { echo "  ok   $1"; pass=$((pass + 1)); }
bad() { echo "  FAIL $1"; fail=$((fail + 1)); }

WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT
cat > "${WORK}/accounts.json" <<'JSON'
[{"email": "load-1@example.com", "password": "x", "diary_id": "d1", "entry_ids": ["e1"], "photo_ids": ["p1"]},
 {"email": "load-2@example.com", "password": "x", "diary_id": "d2", "entry_ids": ["e2"], "photo_ids": ["p2"]}]
JSON
chmod -R a+rX "${WORK}"

inspect() {  # inspect <env...>: k6 inspect's JSON on stdout, its log on stderr
    local args=()
    for e in "$@"; do args+=(-e "$e"); done
    docker run --rm -v "${PWD}/scripts/load:/s:ro" -v "${WORK}:/out:ro" "${IMAGE}" \
        inspect -e ACCOUNTS=/out/accounts.json "${args[@]}" /s/visit.js
}

if out="$(inspect BASE=http://127.0.0.1:8123 2>/dev/null)"; then
    if echo "$out" | python3 -c '
import json, re, sys
s = json.load(sys.stdin)["scenarios"]["visits"]
mins = sum(int(m) * 60 + int(x) for m, x in (re.fullmatch(r"(\d+)m(\d+)s", st["duration"]).groups() for st in s["stages"]))
assert s["executor"] == "ramping-vus", s["executor"]
assert s["stages"][-1]["target"] == 30, s["stages"]
assert mins == 600, mins
'; then ok "visits: 1 to 30 people over 10 minutes"; else bad "visits: wrong ramp: $out"; fi
else bad "visits: inspect failed for a local target"; fi

if out="$(inspect BASE=http://localhost:8123 SCENARIO=sign-ins 2>/dev/null)"; then
    if echo "$out" | python3 -c '
import json, sys
s = json.load(sys.stdin)["scenarios"]
assert list(s) == ["sign-ins"], list(s)
assert s["sign-ins"]["executor"] == "per-vu-iterations" and s["sign-ins"]["vus"] == 30, s
assert s["sign-ins"]["iterations"] == 1, s
'; then ok "sign-ins: 30 people sign in once each"; else bad "sign-ins: wrong scenario: $out"; fi
else bad "sign-ins: inspect failed for a local target"; fi

if out="$(inspect BASE=http://127.0.0.1:9000 PEAK=5 MINUTES=3 2>/dev/null)" \
    && echo "$out" | python3 -c '
import json, sys
st = json.load(sys.stdin)["scenarios"]["visits"]["stages"]
assert [s["target"] for s in st] == [5, 5] and st[0]["duration"] == "2m0s", st
'; then ok "PEAK and MINUTES change the ramp"; else bad "PEAK and MINUTES ignored"; fi

for target in "https://perfectday-api.andrewlass.com" "https://perfectday.andrewlass.com" \
    "http://192.168.1.116:8000" "http://127.0.0.1.example.com:80" "http://127.0.0.1" ""; do
    if log="$(inspect "BASE=${target}" 2>&1 >/dev/null)"; then
        bad "accepted '${target}'"
    elif echo "$log" | grep -q "refusing"; then
        ok "refuses '${target}'"
    else
        bad "'${target}' failed without saying refusing: $log"
    fi
done

if log="$(inspect BASE=http://127.0.0.1:8123 SCENARIO=everything 2>&1 >/dev/null)"; then
    bad "accepted an unknown scenario"
elif echo "$log" | grep -q "refusing"; then ok "refuses an unknown scenario"
else bad "an unknown scenario failed without saying refusing: $log"; fi

echo "load-visit: ${pass} passed, ${fail} failed"
[ "${fail}" -eq 0 ]

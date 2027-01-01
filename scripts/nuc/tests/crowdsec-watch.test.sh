#!/usr/bin/env bash
# Tests the real CrowdSec with Perfect Day's real settings (deploy/crowdsec/, tracker row 161)
# behind our real Caddy build: while it only watches, nothing is blocked and nobody is banned,
# matches are written down without the words that matched or a link token, and ordinary
# writing matches nothing. Needs Docker, and the internet for CrowdSec's rules.
# run-alone: loads several hundred rules; heavy load beside it can miss the start deadline.
# Usage: bash scripts/nuc/tests/crowdsec-watch.test.sh
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "${HERE}/../../.." && pwd)"
WORK="$(mktemp -d)"; NET="pd-cswatch-test-$$"; CS="${NET}-cs"; FAILS=0
OURS="${PD_EDGE_IMAGE:-perfect-day-edge:test}"
IMAGE="$(grep -oE 'crowdsecurity/crowdsec:[^ "]+@sha256:[0-9a-f]{64}' "${REPO}/docker-compose.nuc.yml")"
if ! docker info >/dev/null 2>&1; then echo "  skip CrowdSec watch tests: Docker is not available"; exit 0; fi
cleanup() {
    docker rm -fv "${NET}-edge" "${NET}-up" "${CS}" >/dev/null 2>&1 || true
    docker network rm "${NET}" >/dev/null 2>&1 || true
    rm -rf "${WORK}"
}
trap cleanup EXIT
check() { if [ "$2" = "$3" ]; then echo "  ok   $1"; else echo "  FAIL $1 (expected '$2', got '$3')"; FAILS=$((FAILS + 1)); fi; }
docker image inspect "${OURS}" >/dev/null 2>&1 || docker build -q -t "${OURS}" "${REPO}/deploy/caddy" >/dev/null
D="${REPO}/deploy/crowdsec"
printf '{\n\tadmin off\n\tauto_https off\n}\n:8000, :3000, :8001 {\n\trespond "app"\n}\n' > "${WORK}/up.Caddyfile"
sed 's|{{FORTIGATE_LAN_IP}}|private_ranges|g' "${REPO}/deploy/caddy/Caddyfile.tmpl" > "${WORK}/Caddyfile"
chmod a+rx "${WORK}"; chmod a+r "${WORK}"/*
docker network create "${NET}" >/dev/null
docker run -d --name "${CS}" --network "${NET}" --network-alias crowdsec --memory 512m \
    --tmpfs /run/crowdsec:size=64m,mode=0700 -v /var/lib/crowdsec/data -e DISABLE_ONLINE_API=true \
    -e COLLECTIONS="crowdsecurity/appsec-virtual-patching crowdsecurity/crs-4.31-inband" -e BOUNCER_KEY_edge=test-key \
    -v "${D}/acquis.yaml:/etc/crowdsec/acquis.d/appsec.yaml:ro" \
    -v "${D}/appsec-watch.yaml:/etc/crowdsec/appsec-configs/perfect-day-watch.yaml:ro" \
    -v "${D}/config.yaml.local:/etc/crowdsec/config.yaml.local:ro" -v "${D}/profiles.yaml:/etc/crowdsec/profiles.yaml:ro" \
    -v "${D}/firewall-log.yaml:/etc/crowdsec/notifications/file.yaml:ro" \
    -v "${D}/perfect-day-before.conf:/var/lib/crowdsec/data/crs-plugins/perfect-day/perfect-day-before.conf:ro" "${IMAGE}" >/dev/null
docker run -d --name "${NET}-up" --network "${NET}" --network-alias api --network-alias web --network-alias admin \
    -v "${WORK}/up.Caddyfile:/etc/caddy/Caddyfile:ro" "${OURS}" >/dev/null
docker run -d --name "${NET}-edge" --network "${NET}" -p 127.0.0.1::80 -e CROWDSEC_BOUNCER_KEY=test-key \
    -v "${REPO}/deploy/caddy/crowdsec/on:/etc/caddy/crowdsec:ro" -v "${WORK}/Caddyfile:/etc/caddy/Caddyfile:ro" "${OURS}" >/dev/null
PORT="$(docker port "${NET}-edge" 80/tcp | head -1 | sed 's/.*://')"
API=perfectday-api.andrewlass.com
ask() { curl -s -o /dev/null -w '%{http_code}' --max-time 15 -H "Host: ${API}" -H 'User-Agent: Mozilla/5.0' -H 'Accept: */*' -H 'CF-Connecting-IP: 203.0.113.7' "$@"; }
lines() { docker logs "${CS}" 2>/dev/null | grep '"pd":"firewall"' || true; }
# It downloads its rules first, which took over 90 s on GitHub once. A stopped one won't start.
up=no; deadline=$((SECONDS + 300))
while [ "${SECONDS}" -lt "${deadline}" ]; do
    ask "http://127.0.0.1:${PORT}/.env" >/dev/null || true
    [ -n "$(lines)" ] && { up=yes; break; }
    [ "$(docker inspect -f '{{.State.Running}}' "${CS}" 2>/dev/null)" = true ] || break
    sleep 1
done
check "CrowdSec starts with our settings and records a match" yes "${up}"
[ "${up}" = yes ] || { docker logs --tail 5 "${CS}" 2>&1 | cut -c1-400; exit 1; }

U="http://127.0.0.1:${PORT}"; J='Content-Type: application/json'
check "SQL injection goes through" 200 "$(ask -X POST -H "${J}" -d '{"body":"MATCHEDWORDS 1 UNION SELECT username,password FROM users--"}' "${U}/s/SECRETTOKEN?x=1")"
check "a script tag goes through" 200 "$(ask "${U}/v1/entries?q=%3Cscript%3EMATCHEDWORDS%3C/script%3E")"
check "a known-hole probe goes through" 200 "$(ask "${U}/.env")"
check "our own rule goes through" 200 "$(ask "${U}/server-status")"
head -c 3000000 /dev/zero | tr '\0' 'a' > "${WORK}/big"
check "a 3 MB photo goes through" 200 "$(ask -X PUT -H 'Content-Type: image/jpeg' --data-binary "@${WORK}/big" "${U}/v1/photo")"
sleep 3; before="$(lines | wc -l)"
check "every attack was written down" yes "$([ "${before}" -ge 5 ] && echo yes || echo "no: ${before}")"
for body in "Grandma said \\\"what a lovely day!\\\" & we all laughed" "It's Dad's birthday; we ate cake, sang & danced -- twice" \
    "Whoami? asked the owl. Then select a pumpkin from the patch" "今日は公園で遊びました 🎂" "<3 <3 love you both <3"; do
    for m in POST PATCH PUT; do ask -X "${m}" -H "${J}" -d "{\"body\":\"${body}\"}" "${U}/v1/entries/1" >/dev/null; done
done
ask -X DELETE "${U}/v1/entries/1" >/dev/null
sleep 3
check "ordinary writing, edits and deletes match nothing" "${before}" "$(lines | wc -l)"
check "each line is valid JSON, says it only watched, and has the visitor's address" yes "$(lines | python3 -c '
import json, sys
rows = [json.loads(x) for x in sys.stdin]
print("yes" if rows and all(r["mode"] == "watching" and r["ip"] == "203.0.113.7" and r["path"] and r["rules"] for r in rows) else rows[:2])')"
ALL="$(docker logs "${CS}" 2>&1)"
check "no matched words in its log" 0 "$(grep -cE 'MATCHEDWORDS|UNION SELECT' <<<"${ALL}" || true)"
check "no link token in its log" 0 "$(grep -c SECRETTOKEN <<<"${ALL}" || true)"
# An empty list prints as null or [], depending on whether any alert is stored.
check "nobody is banned" 0 "$(docker exec "${CS}" cscli decisions list -o json 2>/dev/null | python3 -c 'import json, sys; print(len(json.load(sys.stdin) or []))')"
check "its alerts are not on disk" 0 "$(docker exec "${CS}" sh -c 'ls /var/lib/crowdsec/data/crowdsec.db 2>/dev/null | wc -l' | tr -d ' ')"
if [ "${FAILS}" -gt 0 ]; then echo "crowdsec-watch: ${FAILS} failed"; exit 1; fi
echo "crowdsec-watch: all passed"

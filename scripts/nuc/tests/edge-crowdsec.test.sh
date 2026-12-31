#!/usr/bin/env bash
# Tests how the Caddy edge uses CrowdSec (tracker row 161): the real Caddyfile.tmpl with the
# snippets in deploy/caddy/crowdsec/.
#   - a rollback: the old release runs stock Caddy with the NEW Caddyfile (50-rollback.sh keeps
#     it) and no snippet folder. It must start and serve.
#   - off: our Caddy with the empty folder serves, and asks CrowdSec nothing.
#   - on: public requests are checked, the admin panel's never; pages load with CrowdSec down.
# A stand-in answers for CrowdSec, so this needs no rules download. Needs Docker and our edge
# image (PD_EDGE_IMAGE, built from deploy/caddy/Dockerfile when missing).
# Usage: bash scripts/nuc/tests/edge-crowdsec.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "${HERE}/../../.." && pwd)"
WORK="$(mktemp -d)"
NET="pd-edgecs-test-$$"
STOCK="caddy:2-alpine"
OURS="${PD_EDGE_IMAGE:-perfect-day-edge:test}"
FAILS=0

if ! docker info >/dev/null 2>&1; then
    echo "  skip edge CrowdSec tests: Docker is not available"
    exit 0
fi
cleanup() {
    docker rm -f "${NET}-edge" "${NET}-up" "${NET}-cs" >/dev/null 2>&1 || true
    docker network rm "${NET}" >/dev/null 2>&1 || true
    rm -rf "${WORK}"
}
trap cleanup EXIT
check() { if [ "$2" = "$3" ]; then echo "  ok   $1"; else echo "  FAIL $1 (expected '$2', got '$3')"; FAILS=$((FAILS + 1)); fi; }

docker image inspect "${OURS}" >/dev/null 2>&1 || docker build -q -t "${OURS}" "${REPO}/deploy/caddy" >/dev/null

printf '{\n\tadmin off\n\tauto_https off\n}\n:8000, :3000, :8001 {\n\trespond "app"\n}\n' > "${WORK}/up.Caddyfile"
# CrowdSec's protocol: 200 = allow, 403 = block. Blocks any address holding "attack", and
# logs each question. https://docs.crowdsec.net/docs/appsec/protocol
cat > "${WORK}/cs.Caddyfile" <<'EOF'
{
	admin off
	auto_https off
}
:7422 {
	log
	@attack header_regexp X-Crowdsec-Appsec-Uri attack
	respond @attack `{"action":"ban","http_status":403}` 403
	respond `{"action":"allow","http_status":200}` 200
}
:8080 {
	respond "{}" 200
}
EOF
sed 's|{{FORTIGATE_LAN_IP}}|private_ranges|g' "${REPO}/deploy/caddy/Caddyfile.tmpl" > "${WORK}/Caddyfile"
chmod a+r "${WORK}"/*; chmod a+rx "${WORK}"
docker network create "${NET}" >/dev/null
docker run -d --name "${NET}-up" --network "${NET}" --network-alias api --network-alias web --network-alias admin \
    -v "${WORK}/up.Caddyfile:/etc/caddy/Caddyfile:ro" "${STOCK}" >/dev/null
docker run -d --name "${NET}-cs" --network "${NET}" --network-alias crowdsec \
    -v "${WORK}/cs.Caddyfile:/etc/caddy/Caddyfile:ro" "${STOCK}" >/dev/null

PORT=""; ADMIN_PORT=""
start_edge() { # start_edge <image> [docker args...]: 0 once it answers
    local image="$1"; shift
    docker rm -f "${NET}-edge" >/dev/null 2>&1 || true
    docker run -d --name "${NET}-edge" --network "${NET}" -p 127.0.0.1::80 -p 127.0.0.1::8081 \
        -e CROWDSEC_BOUNCER_KEY=test-key "$@" -v "${WORK}/Caddyfile:/etc/caddy/Caddyfile:ro" "${image}" >/dev/null
    PORT="$(docker port "${NET}-edge" 80/tcp 2>/dev/null | head -1 | sed 's/.*://')"
    ADMIN_PORT="$(docker port "${NET}-edge" 8081/tcp 2>/dev/null | head -1 | sed 's/.*://')"
    for _ in $(seq 1 40); do
        [ -n "${PORT}" ] && curl -s -o /dev/null "http://127.0.0.1:${PORT}/" && return 0
        sleep 0.2
    done
    docker logs "${NET}-edge" 2>&1 | tail -2 | cut -c1-300
    return 1
}
code() { curl -s -o /dev/null -w '%{http_code}' --max-time 10 -H "Host: $1" "http://127.0.0.1:${2:-${PORT}}$3"; }
asked() { docker logs "${NET}-cs" 2>&1 | grep -c '"handled request"' || true; }
API=perfectday-api.andrewlass.com; WEB=perfectday.andrewlass.com

echo "Rolled back: stock Caddy, the new Caddyfile, no snippet folder:"
if start_edge "${STOCK}"; then up=yes; else up=no; fi
check "it starts" yes "${up}"
check "the site answers" 200 "$(code "${WEB}" "" /)"

echo "Off: our Caddy with the empty folder:"
if start_edge "${OURS}" -v "${REPO}/deploy/caddy/crowdsec/off:/etc/caddy/crowdsec:ro"; then up=yes; else up=no; fi
check "it starts" yes "${up}"
before="$(asked)"
check "an attack is not checked" 200 "$(code "${API}" "" '/?q=attack')"
check "CrowdSec is asked nothing" "${before}" "$(asked)"

echo "On: our Caddy with the snippets:"
if start_edge "${OURS}" -v "${REPO}/deploy/caddy/crowdsec/on:/etc/caddy/crowdsec:ro"; then up=yes; else up=no; fi
check "it starts" yes "${up}"
check "an ordinary page loads" 200 "$(code "${WEB}" "" /)"
check "the web site is checked" 403 "$(code "${WEB}" "" '/?q=attack')"
check "the API is checked" 403 "$(code "${API}" "" '/?q=attack')"
before="$(asked)"
check "the admin panel is never checked" 200 "$(code x "${ADMIN_PORT}" '/?q=attack')"
check "  ...so its requests never reach CrowdSec" "${before}" "$(asked)"
code "${WEB}" "" '/s/SECRETTOKEN?q=attack' >/dev/null
docker stop -t 1 "${NET}-cs" >/dev/null
check "CrowdSec down: pages still load" 200 "$(code "${WEB}" "" /)"
check "CrowdSec down: the API still answers" 200 "$(code "${API}" "" '/?q=attack')"

echo "Nothing private in Caddy's log, with CrowdSec up or down:"
curl -s -o /dev/null -H "Host: ${API}" -H 'X-Rsvp-Secret: HEADERSECRET' -H 'Cookie: c=HEADERSECRET' \
    -H "Referer: https://${WEB}/s/SECRETTOKEN" "http://127.0.0.1:${PORT}/v1/public/SECRETTOKEN/rsvp"
code "${WEB}" "" '/p/SECRETTOKEN?x=1' >/dev/null
code "${WEB}" "" /sentinel-end >/dev/null
LOG=""
for _ in $(seq 1 40); do
    LOG="$(docker logs "${NET}-edge" 2>&1)"
    case "${LOG}" in *sentinel-end*) break ;; esac
    sleep 0.2
done
check "CrowdSec being down is logged" yes "$(grep -q 'appsec component unavailable' <<<"${LOG}" && echo yes || echo no)"
check "no link token" 0 "$(grep -c SECRETTOKEN <<<"${LOG}" || true)"
check "no secret header or cookie" 0 "$(grep -c HEADERSECRET <<<"${LOG}" || true)"
check "no key" 0 "$(grep -c test-key <<<"${LOG}" || true)"

if [ "${FAILS}" -gt 0 ]; then echo "edge-crowdsec: ${FAILS} failed"; exit 1; fi
echo "edge-crowdsec: all passed"

#!/usr/bin/env bash
# Tests that the Caddy edge hands the API the visitor's real address (tracker row 71).
# Renders the real Caddyfile.tmpl, runs it in Docker in front of a stand-in "api" and
# "web" that echo the X-Forwarded-For they receive, and checks what arrives.
# Needs Docker (pulls caddy:2-alpine); skips itself without it. Runs in `make test-scripts`.
# run-alone: checks that idle connections are reused after 1 s and dropped after 4 s.
# Usage: bash scripts/nuc/tests/edge-client-ip.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "${HERE}/../../.." && pwd)"
WORK="$(mktemp -d)"
NET="pd-edge-test-$$"
IMAGE="caddy:2-alpine"
# Docker picks free host ports (start_edge reads them), so two runs can never clash.
PORT=""
ADMIN_PORT=""
FAILS=0

if ! docker info >/dev/null 2>&1; then
    echo "  skip edge client-IP tests: Docker is not available"
    exit 0
fi

cleanup() {
    docker rm -f "${NET}-edge" "${NET}-up" >/dev/null 2>&1 || true
    docker network rm "${NET}" >/dev/null 2>&1 || true
    rm -rf "${WORK}"
}
trap cleanup EXIT

check() { # check <description> <expected> <actual>
    if [ "$2" = "$3" ]; then echo "  ok   $1"; else echo "  FAIL $1 (expected '$2', got '$3')"; FAILS=$((FAILS + 1)); fi
}
check_not() { # check_not <description> <unwanted> <actual>
    if [ "$2" != "$3" ]; then echo "  ok   $1"; else echo "  FAIL $1 (got '$3')"; FAILS=$((FAILS + 1)); fi
}
check_absent() { # check_absent <description> <unwanted substring> <actual>
    case "$3" in *"$2"*) echo "  FAIL $1 (got '$3')"; FAILS=$((FAILS + 1)) ;; *) echo "  ok   $1" ;; esac
}

# Stand-in upstream: answers on both backend ports with the X-Forwarded-For it was sent.
cat > "${WORK}/upstream.Caddyfile" <<'EOF'
{
	admin off
	auto_https off
}
:8000, :3000, :8001 {
	respond /which-connection "{remote_port}"
	respond "{header.X-Forwarded-For}"
}
EOF

docker network create "${NET}" >/dev/null
docker run -d --name "${NET}-up" --network "${NET}" --network-alias api --network-alias web --network-alias admin \
    -v "${WORK}/upstream.Caddyfile:/etc/caddy/Caddyfile:ro" "${IMAGE}" >/dev/null

# Render the real template the way the deploy does, into a scratch copy.
render() { # render <FORTIGATE_LAN_IP value>
    cp "${REPO}/deploy/caddy/Caddyfile.tmpl" "${WORK}/Caddyfile.tmpl"
    if [ -n "$1" ]; then
        sed "s|{{FORTIGATE_LAN_IP}}|$1|g" "${WORK}/Caddyfile.tmpl" > "${WORK}/Caddyfile"
    else
        sed "s|{{FORTIGATE_LAN_IP}}|private_ranges|g" "${WORK}/Caddyfile.tmpl" > "${WORK}/Caddyfile"
    fi
    # The test must exercise what render-caddyfile.sh produces: same substitution.
    FORTIGATE_LAN_IP="$1" bash "${REPO}/scripts/nuc/render-caddyfile.sh" >/dev/null
    cmp -s "${REPO}/deploy/caddy/Caddyfile" "${WORK}/Caddyfile" || { echo "  FAIL render differs"; FAILS=$((FAILS + 1)); }
}

start_edge() {
    docker rm -f "${NET}-edge" >/dev/null 2>&1 || true
    docker run -d --name "${NET}-edge" --network "${NET}" -p 127.0.0.1::80 -p 127.0.0.1::8081 \
        -v "${WORK}/Caddyfile:/etc/caddy/Caddyfile:ro" "${IMAGE}" >/dev/null
    PORT="$(docker port "${NET}-edge" 80/tcp | head -1 | sed 's/.*://')"
    ADMIN_PORT="$(docker port "${NET}-edge" 8081/tcp | head -1 | sed 's/.*://')"
    for _ in $(seq 1 50); do
        curl -s -o /dev/null "http://127.0.0.1:${PORT}/" && return 0
        sleep 0.2
    done
    echo "  FAIL edge did not start"; docker logs "${NET}-edge" | tail -5; exit 1
}

ask() { # ask <host> [curl header args...]: what the backend saw as X-Forwarded-For
    local host="$1"; shift
    curl -s --max-time 5 -H "Host: ${host}" "$@" "http://127.0.0.1:${PORT}/"
}

API=perfectday-api.andrewlass.com
WEB=perfectday.andrewlass.com

echo "Trusted hop (dev fallback private_ranges: the test's own requests come from Docker's gateway):"
render ""
start_edge
check "API gets the visitor from CF-Connecting-IP" "203.0.113.7" "$(ask "${API}" -H 'CF-Connecting-IP: 203.0.113.7')"
check "web gets it too" "203.0.113.7" "$(ask "${WEB}" -H 'CF-Connecting-IP: 203.0.113.7')"
check "a forged X-Forwarded-For is replaced, not passed on" "203.0.113.7" \
    "$(ask "${API}" -H 'CF-Connecting-IP: 203.0.113.7' -H 'X-Forwarded-For: 198.51.100.9')"
GW="$(ask "${API}")"
check_not "without CF-Connecting-IP the backend gets the connecting address" "" "${GW}"
check_absent "  ...and never a forged X-Forwarded-For" "198.51.100.9" "$(ask "${API}" -H 'X-Forwarded-For: 198.51.100.9')"

echo "The admin panel's listener (:8081, tracker row 62) trusts no forwarded header:"
ask_admin() { curl -s --max-time 5 "$@" "http://127.0.0.1:${ADMIN_PORT}/"; }
# Here the gateway is a trusted hop (private_ranges), as the FortiGate is on the NUC.
check "the admin backend gets the connecting address" "${GW}" "$(ask_admin)"
check "  ...not CF-Connecting-IP, even from a trusted hop" "${GW}" \
    "$(ask_admin -H 'CF-Connecting-IP: 203.0.113.9')"
check "  ...and not a forged X-Forwarded-For" "${GW}" \
    "$(ask_admin -H 'X-Forwarded-For: 203.0.113.9')"
check "  ...whatever Host is sent" "${GW}" \
    "$(ask_admin -H 'Host: perfectday-api.andrewlass.com' -H 'CF-Connecting-IP: 203.0.113.9')"
check "the public listener never reaches the admin backend" "Not Found" \
    "$(ask 'perfectday-admin.andrewlass.com')"

echo "Idle backend connections are reused briefly, then dropped before the backend closes them (design/edge-keepalive.md):"
# The backend answers with the port Caddy connected from: same port, same connection.
which() { curl -s --max-time 5 -H "Host: $1" "http://127.0.0.1:${PORT}/which-connection"; }
for HOST in "${API}" "${WEB}"; do
    FIRST="$(which "${HOST}")"; sleep 1
    check "${HOST}: reused after 1 second" "${FIRST}" "$(which "${HOST}")"
    sleep 4
    check_not "${HOST}: not reused after 4 seconds" "${FIRST}" "$(which "${HOST}")"
done

echo "Untrusted hop (FORTIGATE_LAN_IP names some other device):"
render "192.0.2.1"
start_edge
check "CF-Connecting-IP from an untrusted hop is ignored" "${GW}" "$(ask "${API}" -H 'CF-Connecting-IP: 203.0.113.7')"
check "  ...and so is a forged X-Forwarded-For" "${GW}" "$(ask "${API}" -H 'X-Forwarded-For: 198.51.100.9')"
check "the admin listener still gets the connecting address" "${GW}" \
    "$(ask_admin -H 'CF-Connecting-IP: 203.0.113.9')"

echo "The deploy warns when FORTIGATE_LAN_IP is not the NUC's default gateway:"
OUT="$(FORTIGATE_LAN_IP=192.0.2.1 PD_DEFAULT_GATEWAY=192.0.2.254 bash "${REPO}/scripts/nuc/render-caddyfile.sh" 2>&1)"
check "a mismatch prints a warning" "yes" "$(case "${OUT}" in *WARNING*192.0.2.254*) echo yes ;; *) echo no ;; esac)"
OUT="$(FORTIGATE_LAN_IP=192.0.2.254 PD_DEFAULT_GATEWAY=192.0.2.254 bash "${REPO}/scripts/nuc/render-caddyfile.sh" 2>&1)"
check_absent "a match prints none" "WARNING" "${OUT}"
OUT="$(FORTIGATE_LAN_IP= PD_DEFAULT_GATEWAY=192.0.2.254 bash "${REPO}/scripts/nuc/render-caddyfile.sh" 2>&1)"
check_absent "the dev fallback prints none" "WARNING" "${OUT}"

echo "Public link tokens stay out of the access log:"
ask_path() { # ask_path <host> <path>
    curl -s --max-time 5 -o /dev/null -H "Host: $1" "http://127.0.0.1:${PORT}$2"
}
ask_path "${WEB}" "/p/SECRETTOKEN?x=1"
ask_path "${API}" "/v1/public/SECRETTOKEN/claims"
# The send-photos link (row 72) and the sign-in links its page shows carry the token too.
ask_path "${WEB}" "/s/SECRETTOKEN"
ask_path "${WEB}" "/login?next=%2Fs%2FSECRETTOKEN"
ask_path "${WEB}" "/register?next=%2Fs%2FSECRETTOKEN&x=1"
# Next.js names the page a visitor is on in a header of every request that page makes.
ask_from() { # ask_from <path>
    curl -s --max-time 5 -o /dev/null -H "Host: ${WEB}" -H "Next-Url: $1" "http://127.0.0.1:${PORT}/login?_rsc=1"
}
for FROM in /s/friend- /p/ /confirm/ /reset/ /restore/ /invite/; do ask_from "${FROM}PAGETOKEN1"; done
# Guest secrets ride in headers; the access log records request headers unless filtered.
ask_secret() { # ask_secret <path> <header line>
    curl -s --max-time 5 -o /dev/null -X DELETE -H "Host: ${API}" -H "$2" "http://127.0.0.1:${PORT}$1"
}
ask_secret "/v1/public/SECRETTOKEN/rsvp" "X-Rsvp-Secret: RSVPSECRETVALUE1"
ask_secret "/v1/public/SECRETTOKEN/claims/abc" "X-Claim-Secret: CLAIMSECRETVALUE1"
ask_secret "/v1/public/SECRETTOKEN/photos/abc" "X-Photo-Secret: sentinel-photo-PHOTOSECRETVALUE1"
# Requests run one after another and Caddy logs each when it finishes, so once a final
# sentinel request is in the log, every earlier request's line is there too. Waiting on it
# (not on an earlier request's line) keeps the absence checks below from passing vacuously.
wait_for_log() { # wait_for_log <marker>: sets EDGE_LOG once it holds the marker
    for _ in $(seq 1 50); do
        EDGE_LOG="$(docker logs "${NET}-edge" 2>&1)"
        case "${EDGE_LOG}" in *"$1"*) return 0 ;; esac
        sleep 0.2
    done
    echo "  FAIL the log never showed the sentinel $1"; FAILS=$((FAILS + 1))
}
# The admin panel's session cookie (row 62) is a password-equivalent while it lives.
curl -s --max-time 5 -o /dev/null -H "Cookie: pd_admin=ADMINCOOKIEVALUE1" "http://127.0.0.1:${ADMIN_PORT}/"
ask_path "${API}" "/sentinel-phase-one-7f3a"
wait_for_log "sentinel-phase-one-7f3a"
check_absent "the access log never holds the admin session cookie" "ADMINCOOKIEVALUE1" "${EDGE_LOG}"
check_absent "the access log never holds a public token" "SECRETTOKEN" "${EDGE_LOG}"
check_absent "the access log never holds the token of the page a request came from" "PAGETOKEN1" "${EDGE_LOG}"
check_absent "the access log never holds an RSVP secret header" "RSVPSECRETVALUE1" "${EDGE_LOG}"
check_absent "the access log never holds a claim secret header" "CLAIMSECRETVALUE1" "${EDGE_LOG}"
check_absent "the access log never holds a guest photo secret header" "PHOTOSECRETVALUE1" "${EDGE_LOG}"
check "the log still holds /p/[redacted]" "yes" "$(case "${EDGE_LOG}" in *'/p/[redacted]'*) echo yes ;; *) echo no ;; esac)"
check "and /v1/public/[redacted]" "yes" "$(case "${EDGE_LOG}" in *'/v1/public/[redacted]'*) echo yes ;; *) echo no ;; esac)"
check "and /s/[redacted]" "yes" "$(case "${EDGE_LOG}" in *'/s/[redacted]'*) echo yes ;; *) echo no ;; esac)"
check "and next=%2Fs%2F[redacted]" "yes" "$(case "${EDGE_LOG}" in *'next=%2Fs%2F[redacted]&x=1'*) echo yes ;; *) echo no ;; esac)"

echo "Public link tokens stay out of Caddy's error log (upstream down):"
docker rm -f "${NET}-up" >/dev/null
ask_path "${WEB}" "/p/SECRETTOKEN2?x=1"
ask_path "${API}" "/v1/public/SECRETTOKEN2/x"
ask_path "${WEB}" "/s/SECRETTOKEN2"
ask_path "${WEB}" "/login?next=%2Fs%2FSECRETTOKEN2"
ask_from "/s/friend-PAGETOKEN2"
ask_secret "/v1/public/SECRETTOKEN2/rsvp" "X-Rsvp-Secret: RSVPSECRETVALUE2"
ask_secret "/v1/public/SECRETTOKEN2/claims/abc" "X-Claim-Secret: CLAIMSECRETVALUE2"
ask_secret "/v1/public/SECRETTOKEN2/photos/abc" "X-Photo-Secret: sentinel-photo-PHOTOSECRETVALUE2"
curl -s --max-time 5 -o /dev/null -H "Cookie: pd_admin=ADMINCOOKIEVALUE2" "http://127.0.0.1:${ADMIN_PORT}/"
ask_path "${API}" "/sentinel-phase-two-9c1d"
wait_for_log "sentinel-phase-two-9c1d"
check_absent "an upstream error never holds the admin session cookie" "ADMINCOOKIEVALUE2" "${EDGE_LOG}"
check "the upstream errors were logged at all" "yes" "$(case "${EDGE_LOG}" in *'"level":"error"'*) echo yes ;; *) echo no ;; esac)"
check_absent "an upstream error never holds a public token" "SECRETTOKEN2" "${EDGE_LOG}"
check_absent "an upstream error never holds the token of the page a request came from" "PAGETOKEN2" "${EDGE_LOG}"
check_absent "an upstream error never holds an RSVP secret header" "RSVPSECRETVALUE2" "${EDGE_LOG}"
check_absent "an upstream error never holds a claim secret header" "CLAIMSECRETVALUE2" "${EDGE_LOG}"
check_absent "an upstream error never holds a guest photo secret header" "PHOTOSECRETVALUE2" "${EDGE_LOG}"

echo
if [ "${FAILS}" -eq 0 ]; then echo "All edge client-IP tests passed."; else echo "${FAILS} failed."; exit 1; fi

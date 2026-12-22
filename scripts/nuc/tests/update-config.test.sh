#!/usr/bin/env bash
# Tests for scripts/nuc/15-update-config.sh. Runs on any machine with bash, python3 and jq;
# never touches /etc. Not wired into CI yet.
# Usage: bash scripts/nuc/tests/update-config.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT="${HERE}/../15-update-config.sh"
WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT

FAILS=0
check() { # check <description> <command...>
    local desc="$1"; shift
    if "$@"; then echo "  ok   ${desc}"; else echo "  FAIL ${desc}"; FAILS=$((FAILS + 1)); fi
}
val() { grep -E "^$2=" "$1" | tail -1 | cut -d= -f2-; }

setup() {
    rm -rf "${WORK:?}"/*
    cat > "${WORK}/app.env" <<'EOF'
ENV=production
MASTER_SECRET=keep-me
CORS_ORIGINS=["https://diary.perfectday.andrewlass.com"]
GOOGLE_CLIENT_ID=old-id.apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=old-secret
GOOGLE_REDIRECT_URI=https://api.diary.perfectday.andrewlass.com/v1/integrations/google/callback
NEXT_PUBLIC_API_URL=https://api.diary.perfectday.andrewlass.com
EOF
    chmod 600 "${WORK}/app.env"
    # The broken file seen on the NUC: a newline pasted inside the token string.
    printf '{\n  "cloudflare": [\n    {\n      "authentication": { "api_token": "Tok0123456789abcdefghijklmnopqrstuvwxyzA\n" },\n      "zone_id": "abcdef0123456789abcdef0123456789",\n      "subdomains": ["diary.perfectday"],\n      "proxied": false\n    }\n  ],\n  "a": true\n}\n' > "${WORK}/ddns.json"
    chmod 600 "${WORK}/ddns.json"
    cat > "${WORK}/nuc-client.json" <<'EOF'
{"web":{"client_id":"new-id.apps.googleusercontent.com","client_secret":"new-secret",
"javascript_origins":["https://perfectday.andrewlass.com"],
"redirect_uris":["https://perfectday-api.andrewlass.com/v1/integrations/google/callback"]}}
EOF
    cat > "${WORK}/local-client.json" <<'EOF'
{"web":{"client_id":"local-id.apps.googleusercontent.com","client_secret":"local-secret",
"javascript_origins":["http://localhost"],
"redirect_uris":["http://localhost:8000/v1/integrations/google/callback"]}}
EOF
}

run() { PD_APP_ENV="${WORK}/app.env" PD_DDNS_CONFIG="${WORK}/ddns.json" PD_ALLOW_NONROOT=1 bash "${SCRIPT}" "$@"; }

echo "hostnames and Google client"
setup
OUT="$(run --google-client "${WORK}/nuc-client.json")"
E="${WORK}/app.env"
check "CORS is the web origin"        test "$(val "$E" CORS_ORIGINS)" = '["https://perfectday.andrewlass.com"]'
check "redirect URI is the API host"  test "$(val "$E" GOOGLE_REDIRECT_URI)" = "https://perfectday-api.andrewlass.com/v1/integrations/google/callback"
check "web API URL is the API host"   test "$(val "$E" NEXT_PUBLIC_API_URL)" = "https://perfectday-api.andrewlass.com"
check "client ID from the file"       test "$(val "$E" GOOGLE_CLIENT_ID)" = "new-id.apps.googleusercontent.com"
check "secret from the file"          test "$(val "$E" GOOGLE_CLIENT_SECRET)" = "new-secret"
check "web client ID added"           test "$(val "$E" NEXT_PUBLIC_GOOGLE_CLIENT_ID)" = "new-id.apps.googleusercontent.com"
check "other keys untouched"          test "$(val "$E" MASTER_SECRET)" = "keep-me"
check "mode stays 600"                test "$(stat -c %a "$E")" = "600"
check "backup kept"                   bash -c "ls '${WORK}'/app.env.bak-* >/dev/null"
check "backup has the old values"     bash -c "grep -q '^GOOGLE_CLIENT_SECRET=old-secret' '${WORK}'/app.env.bak-*"
check "secret never printed"          bash -c "! grep -q 'new-secret' <<< \"\$1\"" _ "${OUT}"

echo "DDNS config repaired"
D="${WORK}/ddns.json"
check "valid JSON now"                bash -c "jq -e . \"$D\" >/dev/null"
check "token kept, stray newline gone" test "$(jq -r '.cloudflare[0].authentication.api_token' "$D")" = "Tok0123456789abcdefghijklmnopqrstuvwxyzA"
check "zone kept"                     test "$(jq -r '.cloudflare[0].zone_id' "$D")" = "abcdef0123456789abcdef0123456789"
check "new subdomains"                test "$(jq -c '.cloudflare[0].subdomains' "$D")" = '["perfectday","perfectday-api","perfectday-media"]'
check "proxied true"                  test "$(jq '.cloudflare[0].proxied' "$D")" = "true"
check "mode stays 600"                test "$(stat -c %a "$D")" = "600"
check "token never printed"           bash -c "! grep -q 'Tok0123' <<< \"\$1\"" _ "${OUT}"

echo "refuses the wrong client file"
setup
if run --google-client "${WORK}/local-client.json" >/dev/null 2>&1; then RC=0; else RC=1; fi
check "exits non-zero"                test "$RC" = 1
check "app.env unchanged"             test "$(val "${WORK}/app.env" GOOGLE_CLIENT_ID)" = "old-id.apps.googleusercontent.com"

echo "without a client file, only hostnames change"
setup
run >/dev/null
check "client ID untouched"           test "$(val "${WORK}/app.env" GOOGLE_CLIENT_ID)" = "old-id.apps.googleusercontent.com"
check "redirect URI updated"          test "$(val "${WORK}/app.env" GOOGLE_REDIRECT_URI)" = "https://perfectday-api.andrewlass.com/v1/integrations/google/callback"

echo "a DDNS file with no token is reported, not silently kept"
setup
printf '{"cloudflare":[{"zone_id":"abcdef0123456789abcdef0123456789"}]}\n' > "${WORK}/ddns.json"
if OUT2="$(run 2>&1)"; then RC=0; else RC=$?; fi
check "exits non-zero"                test "$RC" != 0
check "says what is wrong"            bash -c "grep -q 'no API token' <<< \"\$1\"" _ "${OUT2}"
check "app.env still updated"         test "$(val "${WORK}/app.env" NEXT_PUBLIC_API_URL)" = "https://perfectday-api.andrewlass.com"

echo "--google-client without a file"
setup
if OUT3="$(run --google-client 2>&1)"; then RC=0; else RC=$?; fi
check "exits non-zero"                test "$RC" != 0
check "prints usage"                  bash -c "grep -q 'Usage' <<< \"\$1\"" _ "${OUT3}"

echo "a placeholder token is not kept"
setup
# What the NUC really had: a newline and an "x" in place of each value.
printf '{\n "cloudflare": [ { "authentication": { "api_token": "\nx" }, "zone_id": "\nx" } ]\n}\n' > "${WORK}/ddns.json"
cp "${WORK}/ddns.json" "${WORK}/ddns.orig"
if OUT4="$(run 2>&1)"; then RC=0; else RC=$?; fi
check "exits non-zero"                test "$RC" != 0
check "DDNS file unchanged"           cmp -s "${WORK}/ddns.json" "${WORK}/ddns.orig"
check "says it is not a real token"   bash -c "grep -qi 'not a Cloudflare' <<< \"\$1\"" _ "${OUT4}"

TOKEN="AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-Ab"   # 40 characters, like a Cloudflare token
ZONE="0123456789abcdef0123456789abcdef"

echo "--ddns-credentials writes a working config from typed values"
setup
rm -f "${WORK}/ddns.json"
OUT5="$(printf '%s\n%s\n' "${TOKEN}" "${ZONE}" | run --ddns-credentials 2>&1)"
D="${WORK}/ddns.json"
check "file created"                  test -f "$D"
check "token stored"                  test "$(jq -r '.cloudflare[0].authentication.api_token' "$D" 2>/dev/null)" = "${TOKEN}"
check "zone stored"                   test "$(jq -r '.cloudflare[0].zone_id' "$D" 2>/dev/null)" = "${ZONE}"
check "proxied true"                  test "$(jq '.cloudflare[0].proxied' "$D" 2>/dev/null)" = "true"
check "mode 600"                      test "$(stat -c %a "$D" 2>/dev/null)" = "600"
check "token never printed"           bash -c "! grep -q 'AbCdEf' <<< \"\$1\"" _ "${OUT5}"

echo "--ddns-credentials refuses a bad zone ID"
setup
cp "${WORK}/ddns.json" "${WORK}/ddns.orig"
if printf '%s\n%s\n' "${TOKEN}" "not-a-zone" | run --ddns-credentials >/dev/null 2>&1; then RC=0; else RC=$?; fi
check "exits non-zero"                test "$RC" != 0
check "DDNS file unchanged"           cmp -s "${WORK}/ddns.json" "${WORK}/ddns.orig"

echo "--ddns-credentials refuses a Global API Key (cfk_)"
setup
cp "${WORK}/ddns.json" "${WORK}/ddns.orig"
GLOBAL_KEY="cfk_0123456789abcdefABCDEF0123456789abcdefAB01234567"   # 52 chars, like a Global API Key
if OUT6="$(printf '%s\n%s\n' "${GLOBAL_KEY}" "${ZONE}" | run --ddns-credentials 2>&1)"; then RC=0; else RC=$?; fi
check "exits non-zero"                test "$RC" != 0
check "DDNS file unchanged"           cmp -s "${WORK}/ddns.json" "${WORK}/ddns.orig"
check "names the Global API Key"      bash -c "grep -q 'Global API Key' <<< \"\$1\"" _ "${OUT6}"
check "key never printed"             bash -c "! grep -q 'cfk_0123' <<< \"\$1\"" _ "${OUT6}"

echo "--ddns-credentials accepts a new-format user token (cfut_)"
setup
NEW_TOKEN="cfut_0123456789abcdefABCDEF0123456789abcdefAB0123abcd"
printf '%s\n%s\n' "${NEW_TOKEN}" "${ZONE}" | run --ddns-credentials >/dev/null 2>&1
check "token stored"                  test "$(jq -r '.cloudflare[0].authentication.api_token' "${WORK}/ddns.json")" = "${NEW_TOKEN}"

echo "--llm-gateway sets the URL and key (row 28)"
setup
GW_KEY="sk-0123456789abcdefghij"
OUT7="$(printf 'http://litellm:4000/v1\n%s\n' "${GW_KEY}" | run --llm-gateway 2>&1)"
E="${WORK}/app.env"
check "URL written"                   test "$(val "$E" LLM_GATEWAY_URL)" = "http://litellm:4000/v1"
check "key written"                   test "$(val "$E" LLM_GATEWAY_KEY)" = "${GW_KEY}"
check "mode stays 600"                test "$(stat -c %a "$E")" = "600"
check "backup kept"                   bash -c "ls '${WORK}'/app.env.bak-* >/dev/null"
check "key never printed"             bash -c "! grep -q 'sk-0123' <<< \"\$1\"" _ "${OUT7}"
check "other keys untouched"          test "$(val "$E" MASTER_SECRET)" = "keep-me"

echo "--llm-gateway: an empty URL line means the default"
setup
printf '\n%s\n' "${GW_KEY}" | run --llm-gateway >/dev/null 2>&1
check "default URL"                   test "$(val "${WORK}/app.env" LLM_GATEWAY_URL)" = "http://litellm:4000/v1"

echo "--llm-gateway refuses a key that is not a LiteLLM key"
setup
cp "${WORK}/app.env" "${WORK}/app.orig"
if printf 'http://litellm:4000/v1\n%s\n' "notakey-0123456789abcdef" | run --llm-gateway >/dev/null 2>&1; then RC=0; else RC=$?; fi
check "exits non-zero"                test "$RC" != 0
check "app.env unchanged"             cmp -s "${WORK}/app.env" "${WORK}/app.orig"
if printf 'http://litellm:4000/v1\n%s\n' "sk-short" | run --llm-gateway >/dev/null 2>&1; then RC=0; else RC=$?; fi
check "short key exits non-zero"      test "$RC" != 0
check "app.env still unchanged"       cmp -s "${WORK}/app.env" "${WORK}/app.orig"

echo "--llm-gateway refuses a URL that is not http(s)"
setup
cp "${WORK}/app.env" "${WORK}/app.orig"
if printf 'litellm:4000\n%s\n' "${GW_KEY}" | run --llm-gateway >/dev/null 2>&1; then RC=0; else RC=$?; fi
check "exits non-zero"                test "$RC" != 0
check "app.env unchanged"             cmp -s "${WORK}/app.env" "${WORK}/app.orig"

echo "--llm-gateway with --google-client does both"
setup
printf 'http://litellm:4000/v1\n%s\n' "${GW_KEY}" | run --llm-gateway --google-client "${WORK}/nuc-client.json" >/dev/null 2>&1
check "key written"                   test "$(val "${WORK}/app.env" LLM_GATEWAY_KEY)" = "${GW_KEY}"
check "client ID written"             test "$(val "${WORK}/app.env" GOOGLE_CLIENT_ID)" = "new-id.apps.googleusercontent.com"

# Row 81: Grafana Cloud. The token lives in grafana.env (root, 600) only; app.env gets the
# switch (where the apps send, the profile), never a Grafana value.
G="${WORK}/grafana.env"
GF_ENDPOINT="https://otlp-gateway-prod-us-west-0.grafana.net/otlp"
GF_INSTANCE="1234567"
GF_TOKEN="glc_eyJvIjoiMTIzIiwibiI6InBkLXdyaXRlIiwiayI6IlNlY3JldFRva2VuVmFsdWUifQ=="
# A stand-in for docker: logs its arguments; `ps -aq` prints the ids in ${FAKEBIN}/ids.
FAKEBIN="$(mktemp -d)"
trap 'rm -rf "${WORK}" "${FAKEBIN}"' EXIT
cat > "${FAKEBIN}/docker" <<'SH'
#!/usr/bin/env bash
echo "docker $*" >> "$(dirname "$0")/docker.log"
if [ "$1 $2" = "ps -aq" ]; then cat "$(dirname "$0")/ids" 2>/dev/null || true; fi
SH
chmod +x "${FAKEBIN}/docker"
grafana_run() { PATH="${FAKEBIN}:${PATH}" PD_GRAFANA_ENV="${G}" run "$@"; }
no_token_in() { ! grep -rqF "${GF_TOKEN}" "$@" 2>/dev/null; }

echo "--grafana-cloud writes grafana.env (600) and nothing secret to app.env"
setup
RC=0; OUT8="$(printf '%s\n%s\n%s\n' "${GF_ENDPOINT}" "${GF_INSTANCE}" "${GF_TOKEN}" | grafana_run --grafana-cloud 2>&1)" || RC=$?
E="${WORK}/app.env"
check "exits 0"                       test "$RC" = 0
check "endpoint written"              test "$(val "$G" GRAFANA_OTLP_ENDPOINT 2>/dev/null)" = "${GF_ENDPOINT}"
check "instance ID written"           test "$(val "$G" GRAFANA_INSTANCE_ID 2>/dev/null)" = "${GF_INSTANCE}"
check "token written"                 test "$(val "$G" GRAFANA_OTLP_TOKEN 2>/dev/null)" = "${GF_TOKEN}"
check "grafana.env is mode 600"       test "$(stat -c %a "$G" 2>/dev/null)" = "600"
check "no Grafana setting in app.env" bash -c "! grep -q '^GRAFANA_' '$E'"
check "the token is in no app.env copy" no_token_in "$E" "${WORK}"/app.env.bak-*
check "token never printed"           bash -c '! grep -qF "$1" <<<"$2"' _ "${GF_TOKEN}" "${OUT8}"
check "apps send to the collector"    test "$(val "$E" OTEL_EXPORTER_OTLP_ENDPOINT)" = "http://telemetry:4318"
check "admin card reads the collector" test "$(val "$E" ADMIN_TELEMETRY_URL)" = "http://telemetry:12345"
check "telemetry profile on"          test "$(val "$E" COMPOSE_PROFILES)" = "telemetry"
check "says 40-update.sh applies it"  bash -c 'grep -q "40-update.sh" <<<"$1"' _ "${OUT8}"
check "on: nothing recreated here (40-update.sh does it)" bash -c "! grep -q 'force-recreate' '${FAKEBIN}/docker.log' 2>/dev/null"
check "other keys untouched"          test "$(val "$E" MASTER_SECRET)" = "keep-me"

echo "--grafana-cloud again replaces the values, one line each, still 600"
chmod 644 "$G" 2>/dev/null || true
NEW_GF_TOKEN="glc_eyJvIjoiNDU2IiwibiI6InBkLXdyaXRlIiwiayI6Ik90aGVyVG9rZW5WYWx1ZSJ9"
printf '%s\n%s\n%s\n' "${GF_ENDPOINT}" 7654321 "${NEW_GF_TOKEN}" | grafana_run --grafana-cloud >/dev/null 2>&1 || true
check "new token"                     test "$(val "$G" GRAFANA_OTLP_TOKEN)" = "${NEW_GF_TOKEN}"
check "new instance"                  test "$(val "$G" GRAFANA_INSTANCE_ID)" = 7654321
check "one line each"                 test "$(grep -c '^GRAFANA_' "$G")" = 3
check "mode back to 600"              test "$(stat -c %a "$G")" = "600"
check "no copy of grafana.env kept"   bash -c "! ls '${G}'.bak-* >/dev/null 2>&1"
check "one profile line, no repeat"   test "$(grep -c '^COMPOSE_PROFILES=' "$E")$(val "$E" COMPOSE_PROFILES)" = "1telemetry"

echo "--grafana-cloud refuses bad input and changes nothing"
for bad in "http://otlp.example/otlp|${GF_INSTANCE}|${GF_TOKEN}|endpoint not https" \
           "${GF_ENDPOINT}|stack-1|${GF_TOKEN}|instance ID not a number" \
           "${GF_ENDPOINT}|${GF_INSTANCE}|glc_x1|token too short" \
           "${GF_ENDPOINT}|${GF_INSTANCE}|glc_has a space in it 0123456789|token with a space"; do
    IFS='|' read -r b_end b_inst b_tok b_why <<<"${bad}"
    setup
    cp "$E" "${WORK}/app.orig"
    RC=0; OUT9="$(printf '%s\n%s\n%s\n' "${b_end}" "${b_inst}" "${b_tok}" | grafana_run --grafana-cloud 2>&1)" || RC=$?
    check "${b_why}: exits non-zero"   test "$RC" != 0
    check "${b_why}: no grafana.env"   test ! -e "$G"
    check "${b_why}: app.env unchanged" cmp -s "$E" "${WORK}/app.orig"
    check "${b_why}: token not printed" bash -c '! grep -qF "$1" <<<"$2"' _ "${b_tok}" "${OUT9}"
done

echo "--grafana-cloud refuses a value on the command line, never echoing it"
setup
for args in "--grafana-cloud ${GF_TOKEN}" "--grafana-cloud=${GF_TOKEN}"; do
    RC=0; OUT10="$(grafana_run ${args} 2>&1 </dev/null)" || RC=$?
    check "'${args%% *}…': exits 2"    test "$RC" = 2
    check "'${args%% *}…': not echoed" bash -c '! grep -qF "$1" <<<"$2"' _ "${GF_TOKEN}" "${OUT10}"
    check "'${args%% *}…': no grafana.env" test ! -e "$G"
done

echo "--grafana-cloud off removes grafana.env and its copies, and the switch"
setup
printf '%s\n%s\n%s\n' "${GF_ENDPOINT}" "${GF_INSTANCE}" "${GF_TOKEN}" | grafana_run --grafana-cloud >/dev/null 2>&1 || true
printf '%s\n%s\n%s\n' "${GF_ENDPOINT}" "${GF_INSTANCE}" "${NEW_GF_TOKEN}" | grafana_run --grafana-cloud >/dev/null 2>&1 || true
python3 "${HERE}/../lib/envfile.py" set "$E" COMPOSE_PROFILES other,telemetry >/dev/null
# Leftovers an interrupted write could leave, each holding a token.
cp "$G" "${G}.bak-20261221T000000000000Z"; cp "$G" "${G}.tmp-20261221T000000000000Z"
echo c0ffee > "${FAKEBIN}/ids"; : > "${FAKEBIN}/docker.log"
RC=0; OUT11="$(grafana_run --grafana-cloud off 2>&1 </dev/null)" || RC=$?
check "exits 0"                       test "$RC" = 0
check "grafana.env gone"              test ! -e "$G"
check "no copy holding a token left"  bash -c "! ls '${G}'.bak-* >/dev/null 2>&1"
check "no temp file holding a token left" bash -c "! ls '${G}'.tmp-* >/dev/null 2>&1"
check "the collector is removed now"  grep -qx 'docker rm -f c0ffee' "${FAKEBIN}/docker.log"
check "  ...only Perfect Day's"       grep -q 'label=com.docker.compose.project=perfect-day --filter label=com.docker.compose.service=telemetry' "${FAKEBIN}/docker.log"
check "the admin panel is recreated, so its card goes" \
    grep -qx 'docker compose --profile nuc up -d --no-deps --no-build --force-recreate admin' "${FAKEBIN}/docker.log"
check "  ...after the collector is removed" bash -c \
    "test \"\$(grep -n 'rm -f c0ffee' '${FAKEBIN}/docker.log' | cut -d: -f1)\" -lt \"\$(grep -n 'force-recreate admin' '${FAKEBIN}/docker.log' | cut -d: -f1)\""
check "  ...and nothing else is recreated" bash -c "! grep -E 'force-recreate (api|worker|beat|web|telemetry)' '${FAKEBIN}/docker.log'"
check "says the app stops at its next restart" bash -c 'grep -qi "next restart" <<<"$1"' _ "${OUT11}"
check "apps no longer send"           bash -c "! grep -q '^OTEL_EXPORTER_OTLP_ENDPOINT=' '$E'"
check "admin card setting gone"       bash -c "! grep -q '^ADMIN_TELEMETRY_URL=' '$E'"
check "telemetry profile off, others kept" test "$(val "$E" COMPOSE_PROFILES)" = "other"
check "says 40-update.sh stops it"    bash -c 'grep -q "40-update.sh" <<<"$1"' _ "${OUT11}"
rm -f "${FAKEBIN}/ids"; : > "${FAKEBIN}/docker.log"
RC=0; grafana_run --grafana-cloud off >/dev/null 2>&1 </dev/null || RC=$?
check "off again: exits 0"            test "$RC" = 0
check "off again: nothing to remove"  bash -c "! grep -q 'docker rm' '${FAKEBIN}/docker.log'"

echo "a combined run validates every option before writing anything"
setup
cp "$E" "${WORK}/app.orig"
RC=0; OUT12="$(printf '%s\n%s\n%s\n' "${GF_ENDPOINT}" "${GF_INSTANCE}" "${GF_TOKEN}" |
    grafana_run --grafana-cloud --google-client "${WORK}/local-client.json" 2>&1)" || RC=$?
check "bad client file: exits non-zero" test "$RC" != 0
check "bad client file: no grafana.env" test ! -e "$G"
check "bad client file: app.env unchanged" cmp -s "$E" "${WORK}/app.orig"
check "bad client file: says nothing changed" bash -c 'grep -q "Nothing changed" <<<"$1"' _ "${OUT12}"
check "bad client file: never says Grafana is set up" bash -c '! grep -qi "Grafana Cloud set up" <<<"$1"' _ "${OUT12}"
printf '%s\n%s\n%s\n' "${GF_ENDPOINT}" "${GF_INSTANCE}" "${GF_TOKEN}" | grafana_run --grafana-cloud >/dev/null 2>&1 || true
cp "$E" "${WORK}/app.orig"; cp "$G" "${WORK}/grafana.orig"
echo c0ffee > "${FAKEBIN}/ids"; : > "${FAKEBIN}/docker.log"
RC=0; grafana_run --grafana-cloud off --google-client "${WORK}/local-client.json" >/dev/null 2>&1 </dev/null || RC=$?
check "off with a bad client file: exits non-zero" test "$RC" != 0
check "off with a bad client file: grafana.env kept" cmp -s "$G" "${WORK}/grafana.orig"
check "off with a bad client file: app.env unchanged" cmp -s "$E" "${WORK}/app.orig"
check "off with a bad client file: collector left alone" bash -c "! grep -q 'docker rm' '${FAKEBIN}/docker.log'"
check "off with a bad client file: admin left alone" bash -c "! grep -q 'force-recreate admin' '${FAKEBIN}/docker.log'"
rm -f "${FAKEBIN}/ids"

echo "the token stays out of a shell trace (bash -x), and tracing resumes after"
setup
RC=0; OUT13="$(printf '%s\n%s\n%s\n' "${GF_ENDPOINT}" "${GF_INSTANCE}" "${GF_TOKEN}" |
    PATH="${FAKEBIN}:${PATH}" PD_GRAFANA_ENV="${G}" PD_APP_ENV="${WORK}/app.env" PD_DDNS_CONFIG="${WORK}/ddns.json" \
    PD_ALLOW_NONROOT=1 bash -x "${SCRIPT}" --grafana-cloud 2>&1)" || RC=$?
check "exits 0"                       test "$RC" = 0
check "token written"                 test "$(val "$G" GRAFANA_OTLP_TOKEN 2>/dev/null)" = "${GF_TOKEN}"
check "token not in the trace"        bash -c '! grep -qF "$1" <<<"$2"' _ "${GF_TOKEN}" "${OUT13}"
check "tracing resumes after"         bash -c 'grep -q "^+ echo .Done. Apply with" <<<"$1"' _ "${OUT13}"

echo
if [ "${FAILS}" -eq 0 ]; then echo "all passed"; else echo "${FAILS} failed"; exit 1; fi

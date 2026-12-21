#!/usr/bin/env bash
# scripts/nuc/15-update-config.sh — Update an existing NUC's config in place.
#
# Usage: sudo ./scripts/nuc/15-update-config.sh [--google-client <client.json>] [--ddns-credentials]
#                                                [--llm-gateway] [--resend-key]
#
# Sets the public hostnames in /etc/perfect-day/app.env, and, with --google-client,
# the Google OAuth client from the JSON file Google Cloud lets you download for a
# Web client (it must be the "Perfect Day NUC" client: its redirect URI is checked).
# Also rewrites /etc/perfect-day/cloudflare-ddns.config.json with the current names
# and proxied: true, keeping its API token and zone ID. With --ddns-credentials it
# asks for the Cloudflare API token (hidden) and zone ID instead, and creates the
# file if it is missing. With --llm-gateway it asks for the local AI gateway's URL and
# key (hidden) and sets LLM_GATEWAY_URL and LLM_GATEWAY_KEY (row 28; runbook
# deploy/nuc-ops.md § B-LocalAI). With --resend-key it asks for the Resend API key
# (hidden; never on the command line) and sets RESEND_API_KEY (row 127; runbook
# deploy/nuc-ops.md § B-Email). Every run also sets WEB_BASE_URL and API_BASE_URL, the
# addresses in emailed links, from the hostnames.
#
# Never re-run 10-secrets.sh on a running NUC instead: it regenerates MASTER_SECRET,
# and the photos and Google tokens already stored are encrypted with it.
#
# Each file it changes is copied to <file>.bak-<timestamp> first (same mode).
# Secrets are never printed.
set -euo pipefail

WEB_HOST="perfectday.andrewlass.com"
API_HOST="perfectday-api.andrewlass.com"
DDNS_SUBDOMAINS='["perfectday", "perfectday-api", "perfectday-media"]'

APP_ENV="${PD_APP_ENV:-/etc/perfect-day/app.env}"
DDNS_CONFIG="${PD_DDNS_CONFIG:-/etc/perfect-day/cloudflare-ddns.config.json}"

if [ "$(id -u)" -ne 0 ] && [ "${PD_ALLOW_NONROOT:-}" != "1" ]; then
    echo "ERROR: This script must be run as root (use sudo)." >&2
    exit 1
fi

GOOGLE_CLIENT=""
DDNS_PROMPT=""
GATEWAY_PROMPT=""
RESEND_PROMPT=""
USAGE="Usage: $0 [--google-client <client.json>] [--ddns-credentials] [--llm-gateway] [--resend-key]"
# Never echo what follows --resend-key: it may be the key itself.
REFUSE_RESEND_ARG="ERROR: --resend-key takes no value; type the key at its hidden prompt. Nothing changed.
  If you typed the key on the command line, it is in your shell history: remove that key
  in Resend (API Keys) and make a new one."
while [ $# -gt 0 ]; do
    case "$1" in
        --ddns-credentials) DDNS_PROMPT=1; shift ;;
        --llm-gateway) GATEWAY_PROMPT=1; shift ;;
        --resend-key=*) echo "${REFUSE_RESEND_ARG}" >&2; exit 2 ;;
        --resend-key)
            RESEND_PROMPT=1; shift
            if [ $# -gt 0 ] && [[ "$1" != --* ]]; then
                echo "${REFUSE_RESEND_ARG}" >&2; exit 2
            fi ;;
        --google-client)
            if [ $# -lt 2 ] || [ -z "$2" ]; then
                echo "${USAGE}" >&2; exit 2
            fi
            GOOGLE_CLIENT="$2"; shift 2 ;;
        *) echo "${USAGE}" >&2; exit 2 ;;
    esac
done

[ -f "${APP_ENV}" ] || { echo "ERROR: ${APP_ENV} not found." >&2; exit 1; }
if [ -n "${GOOGLE_CLIENT}" ] && [ ! -f "${GOOGLE_CLIENT}" ]; then
    echo "ERROR: ${GOOGLE_CLIENT} not found." >&2; exit 1
fi

STAMP="$(date +%Y%m%d-%H%M%S)"

CF_TOKEN=""
CF_ZONE=""
if [ -n "${DDNS_PROMPT}" ]; then
    # Cloudflare dashboard: My Profile -> API Tokens (Zone.DNS:Edit on andrewlass.com),
    # and the zone ID from the andrewlass.com Overview page.
    read -r -s -p "Cloudflare API token (hidden): " CF_TOKEN; echo >&2
    read -r -p "Cloudflare zone ID for andrewlass.com: " CF_ZONE
fi

GW_URL=""
GW_KEY=""
if [ -n "${GATEWAY_PROMPT}" ]; then
    # The LiteLLM master key from local-llm-project's nuc/.env (LITELLM_MASTER_KEY).
    read -r -p "LiteLLM gateway URL [http://litellm:4000/v1]: " GW_URL
    read -r -s -p "LiteLLM gateway key (hidden): " GW_KEY; echo >&2
    GW_URL="${GW_URL:-http://litellm:4000/v1}"
fi

RESEND_KEY=""
if [ -n "${RESEND_PROMPT}" ]; then
    # Resend dashboard: API Keys -> Create API Key, "Sending access", domain
    # perfectday.andrewlass.com (deploy/nuc-ops.md § B-Email).
    read -r -s -p "Resend API key (hidden): " RESEND_KEY || true; echo >&2
fi

WEB_HOST="${WEB_HOST}" API_HOST="${API_HOST}" DDNS_SUBDOMAINS="${DDNS_SUBDOMAINS}" \
STAMP="${STAMP}" CF_TOKEN="${CF_TOKEN}" CF_ZONE="${CF_ZONE}" DDNS_PROMPT="${DDNS_PROMPT}" \
GATEWAY_PROMPT="${GATEWAY_PROMPT}" GW_URL="${GW_URL}" GW_KEY="${GW_KEY}" \
RESEND_PROMPT="${RESEND_PROMPT}" RESEND_KEY="${RESEND_KEY}" \
python3 -I - "${APP_ENV}" "${DDNS_CONFIG}" "${GOOGLE_CLIENT}" <<'PY'
import json, os, re, shutil, sys

# A Cloudflare API token: 40 characters (older), or cfut_/cfat_ + 40 + checksum (since
# 2026: https://developers.cloudflare.com/fundamentals/api/get-started/token-formats/).
# cfk_ is the Global API Key, which the updater cannot use as a token.
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{32,}")
GLOBAL_KEY_MSG = ("ERROR: that is the Global API Key (it starts with cfk_), not an API token. "
                  "Create a token instead: My Profile -> API Tokens -> Create Token -> "
                  "'Edit zone DNS' for andrewlass.com (it starts with cfut_). Nothing changed.")
ZONE_RE = re.compile(r"[0-9a-f]{32}")

app_env, ddns_config, google_client = sys.argv[1:4]
web, api = os.environ["WEB_HOST"], os.environ["API_HOST"]
stamp = os.environ["STAMP"]
redirect = f"https://{api}/v1/integrations/google/callback"

typed = os.environ.get("DDNS_PROMPT") == "1"
if typed:
    token, zone = os.environ["CF_TOKEN"].strip(), os.environ["CF_ZONE"].strip()
    if token.startswith("cfk_"):
        sys.exit(GLOBAL_KEY_MSG)
    if not TOKEN_RE.fullmatch(token):
        sys.exit("ERROR: that is not a Cloudflare API token (expected 40 letters, digits, - or _). Nothing changed.")
    if not ZONE_RE.fullmatch(zone):
        sys.exit("ERROR: that is not a Cloudflare zone ID (expected 32 hex characters). Nothing changed.")

gateway = os.environ.get("GATEWAY_PROMPT") == "1"
if gateway:
    gw_url, gw_key = os.environ["GW_URL"].strip(), os.environ["GW_KEY"].strip()
    if not re.fullmatch(r"https?://[^\s/]+(/\S*)?", gw_url):
        sys.exit("ERROR: the gateway URL must start with http:// or https://. Nothing changed.")
    if not (gw_key.startswith("sk-") and len(gw_key) >= 20 and re.fullmatch(r"\S+", gw_key)):
        sys.exit("ERROR: that is not a LiteLLM key (it starts with sk- and is at least "
                 "20 characters). Nothing changed.")

resend = os.environ.get("RESEND_PROMPT") == "1"
if resend:
    resend_key = os.environ["RESEND_KEY"].strip()
    # Resend's keys start re_ ("re_c1tpEyD8_NKFus…" in its API reference:
    # https://resend.com/docs/api-reference/api-keys/create-api-key).
    if not re.fullmatch(r"re_[A-Za-z0-9_-]{17,}", resend_key):
        sys.exit("ERROR: that is not a Resend API key (it starts with re_ and is at least "
                 "20 letters, digits, _ or -). Nothing changed.")

values = {
    "CORS_ORIGINS": json.dumps([f"https://{web}"]),
    "GOOGLE_REDIRECT_URI": redirect,
    "NEXT_PUBLIC_API_URL": f"https://{api}",
    # Row 127: the addresses in emailed links (confirm, reset, round-up, unsubscribe).
    "WEB_BASE_URL": f"https://{web}",
    "API_BASE_URL": f"https://{api}",
}

if google_client:
    try:
        client = json.load(open(google_client))["web"]
    except (ValueError, KeyError) as exc:
        sys.exit(f"ERROR: {google_client} is not a Google Web client file ({exc}).")
    if redirect not in client.get("redirect_uris", []):
        sys.exit(f"ERROR: {google_client} does not list {redirect} as a redirect URI. "
                 "Use the 'Perfect Day NUC' client. Nothing changed.")
    if f"https://{web}" not in client.get("javascript_origins", []):
        sys.exit(f"ERROR: {google_client} does not list https://{web} as a JavaScript origin. "
                 "Nothing changed.")
    values["GOOGLE_CLIENT_ID"] = client["client_id"]
    values["GOOGLE_CLIENT_SECRET"] = client["client_secret"]
    values["NEXT_PUBLIC_GOOGLE_CLIENT_ID"] = client["client_id"]

if gateway:
    values["LLM_GATEWAY_URL"] = gw_url
    values["LLM_GATEWAY_KEY"] = gw_key

if resend:
    values["RESEND_API_KEY"] = resend_key


def backup(path):
    dest = f"{path}.bak-{stamp}"
    shutil.copy2(path, dest)  # keeps mode; owner is root either way
    return dest


def write_like(path, text):
    """Replace the file's content, keeping its mode and owner."""
    st = os.stat(path)
    tmp = f"{path}.tmp-{stamp}"
    # Created 0600 so the secrets are never readable by others, even for a moment.
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
    except BaseException:
        os.unlink(tmp)
        raise
    os.chmod(tmp, st.st_mode & 0o777)
    try:
        os.chown(tmp, st.st_uid, st.st_gid)
    except PermissionError:
        pass
    os.replace(tmp, path)


# app.env
lines = open(app_env).read().splitlines()
seen = set()
for i, line in enumerate(lines):
    key = line.split("=", 1)[0].strip()
    if key in values and not line.lstrip().startswith("#"):
        lines[i] = f"{key}={values[key]}"
        seen.add(key)
lines += [f"{k}={v}" for k, v in values.items() if k not in seen]
saved = backup(app_env)
write_like(app_env, "\n".join(lines) + "\n")
print(f"  {app_env}: set {', '.join(values)}")
print(f"  previous version kept at {saved}")

# DDNS config. The NUC's copy was written by an old heredoc and held a stray newline
# and a placeholder ("x") where the token and zone ID belong, which kept the updater
# from ever starting. Read the two values leniently, but only keep real ones.
def ddns_document(token, zone):
    return {
        "cloudflare": [{
            "authentication": {"api_token": token},
            "zone_id": zone,
            "subdomains": json.loads(os.environ["DDNS_SUBDOMAINS"]),
            "proxied": True,
        }],
        "a": True,
        "aaaa": False,
        "purgeUnknownRecords": False,
        "ttl": 300,
    }

if not typed and os.path.exists(ddns_config):
    raw = open(ddns_config).read()
    def grab(name):
        m = re.search(r'"%s"\s*:\s*"([^"]*)"' % name, raw)
        return re.sub(r"[\x00-\x1f\s]", "", m.group(1)) if m else ""
    token, zone = grab("api_token"), grab("zone_id")
    if not token or not zone:
        # Exit non-zero so nobody restarts an updater that cannot work.
        sys.exit(f"ERROR: {ddns_config}: no API token or zone ID found; left unchanged. "
                 "app.env WAS updated. Enter them with --ddns-credentials.")
    if token.startswith("cfk_"):
        sys.exit(f"{ddns_config}: " + GLOBAL_KEY_MSG.replace("Nothing changed.", "app.env WAS updated; the DDNS file was left unchanged. Enter a token with --ddns-credentials."))
    if not TOKEN_RE.fullmatch(token) or not ZONE_RE.fullmatch(zone):
        sys.exit(f"ERROR: {ddns_config}: the stored token or zone ID is not a Cloudflare "
                 "value (a placeholder?); left unchanged. app.env WAS updated. "
                 "Enter them with --ddns-credentials.")

if typed or os.path.exists(ddns_config):
    config = ddns_document(token, zone)
    if os.path.exists(ddns_config):
        saved = backup(ddns_config)
        write_like(ddns_config, json.dumps(config, indent=2) + "\n")
        print(f"  previous version kept at {saved}")
    else:
        fd = os.open(ddns_config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(json.dumps(config, indent=2) + "\n")
        try:
            import grp
            os.chown(ddns_config, 0, grp.getgrnam("docker").gr_gid)
        except (KeyError, PermissionError):
            pass
    print(f"  {ddns_config}: names {', '.join(config['cloudflare'][0]['subdomains'])}, proxied: true")
else:
    print(f"  {ddns_config}: not present; DDNS not configured (add it with --ddns-credentials)")
PY

echo "Done. Apply with: sudo ./scripts/nuc/40-update.sh"

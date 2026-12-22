#!/usr/bin/env bash
# email_env_update <env file>: bring app.env's email settings up to date (row 127, ruling
# R16). Sourced by 40-update.sh; safe to run at every deploy: the second run changes
# nothing. Prints setting names, never values.
#
#  - EMAIL_FROM: the old template's sender (pd@bdsys.net) becomes Perfect Day's own;
#    Resend refuses a sender outside the verified domain. Any other value is kept, with
#    a warning if its address is not at perfectday.andrewlass.com.
#  - WEB_BASE_URL and API_BASE_URL (the links in emails) are added from the web origin
#    in CORS_ORIGINS and from NEXT_PUBLIC_API_URL when missing; existing values are kept.
#    15-update-config.sh sets both from the hostnames.
#  - SENDGRID_API_KEY goes: nothing reads it (the app never sent email through SendGrid).
#    The old template's "# SendGrid" heading above EMAIL_FROM is reworded.
#  - RESEND_API_KEY is added empty when missing, never overwritten. Empty means the app
#    sends nothing; set it with 15-update-config.sh --resend-key (deploy/nuc-ops.md
#    § B-Email).

PD_ENVFILE_PY="${PD_ENVFILE_PY:-$(dirname "${BASH_SOURCE[0]}")/envfile.py}"
PD_EMAIL_FROM_OLD="pd@bdsys.net"
PD_EMAIL_FROM_DEFAULT="Perfect Day <no-reply@perfectday.andrewlass.com>"
PD_EMAIL_DOMAIN="perfectday.andrewlass.com"   # the domain verified in Resend
PD_EMAIL_COMMENT_OLD="# SendGrid (optional — email notifications)"
PD_EMAIL_COMMENT_NEW="# Email (row 127): sent through Resend"

# email_from_check <env file>: warn (never fail) when EMAIL_FROM's address is not at the
# verified domain: Resend would refuse every email. "Name <addr>" or a bare address.
email_from_check() {
    local value addr
    value="$(python3 "${PD_ENVFILE_PY}" get "$1" EMAIL_FROM 2>/dev/null || true)"
    addr="${value##*<}"; addr="${addr%%>*}"; addr="${addr,,}"
    case "${addr}" in
        *@"${PD_EMAIL_DOMAIN}") ;;
        *) echo "  WARNING: EMAIL_FROM is not an address at ${PD_EMAIL_DOMAIN}; Resend will refuse every email." >&2
           echo "  Set it: sudo python3 scripts/nuc/lib/envfile.py set ${1} EMAIL_FROM '${PD_EMAIL_FROM_DEFAULT}'" >&2 ;;
    esac
}

email_env_update() {
    local env_file="$1" ef="${PD_ENVFILE_PY}"
    python3 "${ef}" set-if-equals "${env_file}" EMAIL_FROM "${PD_EMAIL_FROM_OLD}" "${PD_EMAIL_FROM_DEFAULT}"
    python3 "${ef}" ensure-value "${env_file}" EMAIL_FROM "${PD_EMAIL_FROM_DEFAULT}"
    email_from_check "${env_file}"
    # A missing address is not worth a failed deploy: with no Resend key nothing is sent,
    # and --resend-key sets both addresses.
    python3 "${ef}" ensure-origin "${env_file}" WEB_BASE_URL CORS_ORIGINS ||
        echo "  WARNING: WEB_BASE_URL not set; set it with: sudo ./scripts/nuc/15-update-config.sh" >&2
    python3 "${ef}" ensure-origin "${env_file}" API_BASE_URL NEXT_PUBLIC_API_URL ||
        echo "  WARNING: API_BASE_URL not set; set it with: sudo ./scripts/nuc/15-update-config.sh" >&2
    python3 "${ef}" unset "${env_file}" SENDGRID_API_KEY
    python3 "${ef}" replace-comment "${env_file}" "${PD_EMAIL_COMMENT_OLD}" "${PD_EMAIL_COMMENT_NEW}"
    python3 "${ef}" ensure-value "${env_file}" RESEND_API_KEY ""
}

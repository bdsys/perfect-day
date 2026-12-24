#!/usr/bin/env bash
# Reads changed paths, one per line, and prints "true" only if every one is a markdown
# file. No paths, or anything else among them, prints "false", so the full checks run.
# Used by the "changes" job in .github/workflows/ci.yml.
set -euo pipefail
seen=false
while IFS= read -r path || [ -n "${path}" ]; do
    [ -n "${path}" ] || continue
    seen=true
    case "${path}" in
        *.md) ;;
        *) echo false; exit 0 ;;
    esac
done
echo "${seen}"

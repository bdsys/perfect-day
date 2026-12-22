#!/usr/bin/env bash
# scripts/ci/accepted_vulns.py: says when a line in pip-audit-accepted.txt can go.
# PyPI is read from fixture files (--pypi-dir), so no network.
set -u
cd "$(dirname "$(readlink -f "$0")")/../.."
PY="${PYTHON:-python3}"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
pass=0; fail=0
ok()  { echo "  ok   $1"; pass=$((pass + 1)); }
bad() { echo "  FAIL $1"; fail=$((fail + 1)); }

accepted() { printf '# header\n\n%s\n' "$@" > "$T/accepted.txt"; }
audit() {  # audit <fix_versions json>: pillow 13.0.0 with one vuln and an alias
    cat > "$T/audit.json" <<J
{"dependencies": [
  {"name": "pillow", "version": "13.0.0", "vulns": [
    {"id": "CVE-2026-137940", "fix_versions": $1, "aliases": ["GHSA-rr9w-vmjp-9cg9"], "description": "x"}]},
  {"name": "httpx", "version": "0.28.1", "vulns": []}], "fixes": []}
J
}
pypi() {  # pypi <version>...: Pillow's releases on PyPI
    local rel="" v
    for v in "$@"; do rel+="\"$v\": [{\"yanked\": false}],"; done
    mkdir -p "$T/pypi"
    printf '{"info": {"name": "Pillow"}, "releases": {%s}}\n' "${rel%,}" > "$T/pypi/pillow.json"
}
run() { out="$("$PY" scripts/ci/accepted_vulns.py "$T/accepted.txt" "$T/audit.json" --pypi-dir "$T/pypi" 2>&1)"; rc=$?; }
expect() {  # expect <name> <rc> <text in output>
    if [ "$rc" = "$2" ] && grep -qF -- "$3" <<<"$out"; then ok "$1"; else bad "$1 (rc $rc): $out"; fi
}

accepted "CVE-2026-137940 pillow 13.0.0: why"; audit '[]'; pypi 12.2.0 13.0.0
run; expect "no newer release: the line stays" 0 "CVE-2026-137940: still needed (pillow 13.0.0 is the newest release)"

pypi 13.0.0 13.1.0; run
expect "a newer release with no fix listed: time to look" 1 "CVE-2026-137940: pillow 13.1.0 is out (the lock has 13.0.0). Upgrade the lock, rerun pip-audit and remove this line from"

audit '["13.1.0"]'; run
expect "the listed fix is out" 1 "pillow 13.1.0 is out"

audit '["13.2.0"]'; run
expect "a newer release, but not the fix yet" 0 "still needed (its fix, 13.2.0, isn't out yet)"

audit '[]'; pypi 13.0.0 13.1.0rc1 13.1.0.dev0; run
expect "pre-releases don't count" 0 "still needed"

mkdir -p "$T/pypi"; printf '{"releases": {"13.0.0": [{"yanked": false}], "13.1.0": [{"yanked": true}]}}\n' > "$T/pypi/pillow.json"; run
expect "a yanked release doesn't count" 0 "still needed"

pypi 13.0.0; accepted "GHSA-rr9w-vmjp-9cg9 pillow: by its alias"; run
expect "an alias in the list matches" 0 "GHSA-rr9w-vmjp-9cg9: still needed"

accepted "CVE-2026-137940 pillow: why" "PYSEC-2026-1 ecdsa: gone"; run
expect "no longer found: remove the line" 1 "PYSEC-2026-1: pip-audit no longer finds it. Remove this line from"
grep -qF "CVE-2026-137940: still needed" <<<"$out" && ok "the other line is still reported" || bad "the other line: $out"

accepted "CVE-2026-137940 pillow: why"; rm -f "$T/pypi/pillow.json"; run
expect "PyPI unreadable: a warning, never a failure" 0 "WARNING: can't read PyPI for pillow"

printf '# only comments\n\n' > "$T/accepted.txt"; run
expect "an empty list" 0 "nothing accepted"

echo '{"oops":' > "$T/audit.json"; accepted "CVE-2026-137940 pillow: why"; run
expect "unreadable pip-audit output fails" 2 "can't read pip-audit's JSON"

# --warn (CI): a line that can go is a GitHub warning naming it, and never fails the job
# (Security scan is required on main, Andrew 2026-12-22); a broken input still fails.
runw() { out="$("$PY" scripts/ci/accepted_vulns.py "$T/accepted.txt" "$T/audit.json" --pypi-dir "$T/pypi" --warn 2>&1)"; rc=$?; }
accepted "CVE-2026-137940 pillow: why"; audit '[]'; pypi 13.0.0 13.1.0; runw
expect "--warn: a line that can go is a warning, exit 0" 0 "::warning title=accepted.txt: CVE-2026-137940 can come off the list::CVE-2026-137940: pillow 13.1.0 is out"
accepted "CVE-2026-137940 pillow: why" "PYSEC-2026-1 ecdsa: gone"; runw
expect "--warn: an ID no longer found is a warning too" 0 "::warning title=accepted.txt: PYSEC-2026-1 can come off the list::PYSEC-2026-1: pip-audit no longer finds it"
pypi 13.0.0; accepted "CVE-2026-137940 pillow: why"; runw
if [ "$rc" = 0 ] && ! grep -q "::warning" <<<"$out"; then ok "--warn: nothing to do, no warning"; else bad "--warn quiet (rc $rc): $out"; fi
echo '{"oops":' > "$T/audit.json"; runw
expect "--warn: unreadable pip-audit output still fails" 2 "can't read pip-audit's JSON"

if [ "$fail" -eq 0 ]; then echo "accepted-vulns: all passed"; else echo "accepted-vulns: $fail failed"; exit 1; fi

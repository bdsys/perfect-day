#!/usr/bin/env bash
# scripts/ci/docs-only.sh, and how ci.yml uses it: the slow jobs may be skipped only for a
# pull request that changes nothing but markdown, and run whenever that is not certain.
set -u
cd "$(dirname "$(readlink -f "$0")")/../.."
pass=0; fail=0
ok()  { echo "  ok   $1"; pass=$((pass + 1)); }
bad() { echo "  FAIL $1"; fail=$((fail + 1)); }
expect() {  # expect <name> <true|false> <printf text of the paths>
    local out; out="$(printf "$3" | bash scripts/ci/docs-only.sh)"
    if [ "$out" = "$2" ]; then ok "$1"; else bad "$1: got '$out', wanted '$2'"; fi
}
expect "one markdown file"                    true  'design/00-vision.md\n'
expect "several, with a space in a name"      true  'README.md\ndocs/a b.md\ndeploy/nuc.md\n'
expect "last line without a newline"          true  'README.md\nCLAUDE.md'
expect "markdown and code"                    false 'README.md\napps/api/app/main.py\n'
expect "code last, without a newline"         false 'README.md\nMakefile'
expect "the checks themselves"                false '.github/workflows/ci.yml\n'
expect "a name that only contains .md"        false 'docs/notes.md.sh\n'
expect "mdx is code"                          false 'apps/web/src/app/page.mdx\n'
expect "nothing changed: run everything"      false ''
expect "blank lines only: run everything"     false '\n\n'

# ci.yml: which jobs may be skipped, and that they still run if the "changes" job breaks.
if out="$(python3 - <<'P'
import re
text = open(".github/workflows/ci.yml").read()
jobs = dict(re.findall(r"^  ([a-z-]+):\n((?:(?:    .*)?\n)+)", text.split("\njobs:\n")[1], re.M))
GUARD = "    needs: changes\n    if: ${{ !cancelled() && needs.changes.outputs.docs_only != 'true' }}\n"
skippable = {n for n, body in jobs.items() if GUARD in body}
assert skippable == {"lint", "test-integration", "test-web", "docker-build"}, skippable
for name in ("changes", "test-unit", "security-scan"):
    assert not re.search(r"^    (if|needs):", jobs[name], re.M), f"{name} must always run"
P
)" 2>&1; then ok "ci.yml skips only the four slow jobs, and runs them if unsure"; else bad "ci.yml: $out"; fi

echo "docs-only: $pass passed, $fail failed"
[ "$fail" -eq 0 ]

#!/usr/bin/env bash
# Tests for scripts/nuc/05-watchdog.sh: the NUC restarts itself after a hang
# (Andrew, 2026-12-05). Temp dirs only; PD_HOST_ROOT points the script at one
# and PD_WATCHDOG_APPLY=0 skips modprobe, sysctl and systemctl.
# Usage: bash scripts/nuc/tests/watchdog.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT="${HERE}/../05-watchdog.sh"
TOP="$(mktemp -d)"
trap 'rm -rf "${TOP}"' EXIT

FAILS=0
check() { # check <description> <command...>
    local desc="$1"; shift
    if "$@"; then echo "  ok   ${desc}"; else echo "  FAIL ${desc}"; FAILS=$((FAILS + 1)); fi
}
has_line() { grep -qxF "$2" "$1"; }

run() {
    PD_HOST_ROOT="${ROOT}" PD_WATCHDOG_APPLY=0 bash "${SCRIPT}" >"${ROOT}/out.txt" 2>&1
}

echo "writes the three files"
ROOT="$(mktemp -d "${TOP}/r.XXXX")"
run
MOD="${ROOT}/etc/modules-load.d/perfect-day-watchdog.conf"
SYS="${ROOT}/etc/systemd/system.conf.d/90-perfect-day-watchdog.conf"
CTL="${ROOT}/etc/sysctl.d/90-perfect-day-panic.conf"
check "the driver loads at boot" has_line "${MOD}" "iTCO_wdt"
check "systemd feeds the hardware watchdog" has_line "${SYS}" "RuntimeWatchdogSec=60s"
check "the systemd file has its section" has_line "${SYS}" "[Manager]"
check "a panic reboots after 10 s" has_line "${CTL}" "kernel.panic = 10"
check "a soft lockup panics" has_line "${CTL}" "kernel.softlockup_panic = 1"
check "a hard lockup panics" has_line "${CTL}" "kernel.hardlockup_panic = 1"
check "a hung task does not panic (slow disks are not hangs)" bash -c "! grep -q hung_task_panic '${CTL}'"
check "files are 0644" test "$(stat -c %a "${CTL}")" = 644

echo "running twice changes nothing"
before="$(cat "${MOD}" "${SYS}" "${CTL}" | sha256sum)"
run
check "same content" test "$(cat "${MOD}" "${SYS}" "${CTL}" | sha256sum)" = "${before}"

echo "refuses without root when it would apply"
out="$(PD_HOST_ROOT="${ROOT}" bash "${SCRIPT}" 2>&1 || true)"
if [ "$(id -u)" -ne 0 ]; then
    check "says it needs root" grep -q "must be run as root" <<<"${out}"
fi

if [ "${FAILS}" -ne 0 ]; then echo "${FAILS} failed"; exit 1; fi
echo "all passed"

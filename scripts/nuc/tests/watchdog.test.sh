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

echo "writes the files"
ROOT="$(mktemp -d "${TOP}/r.XXXX")"
# A NUC set up before 2026-12-06 has the old modules-load.d file. Ubuntu's blacklist beats it
# ("Module 'iTCO_wdt' is deny-listed (by kmod)"), so it never loaded the driver at boot.
OLD="${ROOT}/etc/modules-load.d/perfect-day-watchdog.conf"
mkdir -p "$(dirname "${OLD}")"
printf '%s\n' "iTCO_wdt" > "${OLD}"
run
UNIT="${ROOT}/etc/systemd/system/perfect-day-watchdog-module.service"
WANTS="${ROOT}/etc/systemd/system/sysinit.target.wants/perfect-day-watchdog-module.service"
SYS="${ROOT}/etc/systemd/system.conf.d/90-perfect-day-watchdog.conf"
CTL="${ROOT}/etc/sysctl.d/90-perfect-day-panic.conf"
# An explicit modprobe ignores the blacklist (checked on the NUC 2026-12-06).
check "a unit loads the driver by name at boot" has_line "${UNIT}" "ExecStart=/usr/sbin/modprobe iTCO_wdt"
check "the unit runs early, before sysinit" has_line "${UNIT}" "Before=sysinit.target"
check "the unit has no default dependencies (it runs in early boot)" has_line "${UNIT}" "DefaultDependencies=no"
check "the unit is a oneshot" has_line "${UNIT}" "Type=oneshot"
# Without it the finished oneshot goes inactive and runs again each time a later unit
# pulls it in: 3 runs per boot were seen on the NUC (row 88).
check "the unit stays active after its one run" has_line "${UNIT}" "RemainAfterExit=yes"
check "the unit installs into sysinit" has_line "${UNIT}" "WantedBy=sysinit.target"
check "the unit is enabled" test "$(readlink "${WANTS}" 2>/dev/null)" = "/etc/systemd/system/perfect-day-watchdog-module.service"
check "the unit is 0644" test "$(stat -c %a "${UNIT}" 2>/dev/null)" = 644
check "the old modules-load.d file is gone" test ! -e "${OLD}"
check "systemd feeds the hardware watchdog" has_line "${SYS}" "RuntimeWatchdogSec=60s"
check "the systemd file has its section" has_line "${SYS}" "[Manager]"
check "a panic reboots after 10 s" has_line "${CTL}" "kernel.panic = 10"
check "a soft lockup panics" has_line "${CTL}" "kernel.softlockup_panic = 1"
check "a hard lockup panics" has_line "${CTL}" "kernel.hardlockup_panic = 1"
check "a hung task does not panic (slow disks are not hangs)" bash -c "! grep -q hung_task_panic '${CTL}'"
check "files are 0644" test "$(stat -c %a "${CTL}")" = 644

echo "running twice changes nothing"
before="$(cat "${UNIT}" "${SYS}" "${CTL}" | sha256sum; readlink "${WANTS}")"
run
check "same content" test "$(cat "${UNIT}" "${SYS}" "${CTL}" | sha256sum; readlink "${WANTS}")" = "${before}"
check "the old file stays gone" test ! -e "${OLD}"

echo "refuses without root when it would apply"
out="$(PD_HOST_ROOT="${ROOT}" bash "${SCRIPT}" 2>&1 || true)"
if [ "$(id -u)" -ne 0 ]; then
    check "says it needs root" grep -q "must be run as root" <<<"${out}"
fi

if [ "${FAILS}" -ne 0 ]; then echo "${FAILS} failed"; exit 1; fi
echo "all passed"

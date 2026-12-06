#!/usr/bin/env bash
# scripts/nuc/05-watchdog.sh — The NUC restarts itself after a hang.
# Run on the NUC as: sudo ./scripts/nuc/05-watchdog.sh
# Idempotent: safe to re-run. Andrew approved it on 2026-12-05 after the NUC
# froze at 13:17 UTC and stayed frozen until he pulled the power.
#
# Three layers, so a hang of any kind ends in a reboot:
#   1. A kernel panic reboots after 10 s (kernel.panic was 0: a panic, or an
#      oops with panic_on_oops=1, froze the box for good).
#   2. A soft or hard CPU lockup panics, so layer 1 reboots it.
#   3. The chipset's hardware watchdog (iTCO_wdt) reboots the box when systemd
#      stops feeding it for 60 s: the case where the kernel is too stuck to panic.
#      Ubuntu blacklists the driver, and the blacklist also stops modules-load.d
#      ("Module 'iTCO_wdt' is deny-listed (by kmod)", seen on the NUC's first
#      reboot, 2026-12-06), so a small unit loads it by name early in boot: an
#      explicit modprobe ignores the blacklist.
# A hung task (one waiting on a slow disk or the NAS) is deliberately not a
# panic: those are slow, not frozen, and a reboot would cut a backup short.
#
# It affects the whole machine, every service on it, not only Perfect Day.
# Undo: delete the files below (the unit, its sysinit.target.wants link, the
# systemd and sysctl files) and reboot.
set -euo pipefail

ROOT="${PD_HOST_ROOT:-}"
APPLY="${PD_WATCHDOG_APPLY:-1}"

if [ "${APPLY}" = 1 ] && [ "$(id -u)" -ne 0 ]; then
    echo "ERROR: This script must be run as root (use sudo)." >&2
    exit 1
fi

UNIT_NAME="perfect-day-watchdog-module.service"
UNIT="${ROOT}/etc/systemd/system/${UNIT_NAME}"
WANTS="${ROOT}/etc/systemd/system/sysinit.target.wants/${UNIT_NAME}"
OLD_MOD="${ROOT}/etc/modules-load.d/perfect-day-watchdog.conf"   # before 2026-12-06; never worked
SYS="${ROOT}/etc/systemd/system.conf.d/90-perfect-day-watchdog.conf"
CTL="${ROOT}/etc/sysctl.d/90-perfect-day-panic.conf"

write() { # write <path> <content>: only when it differs, mode 0644
    local path="$1" content="$2"
    mkdir -p "$(dirname "${path}")"
    if [ ! -f "${path}" ] || [ "$(cat "${path}")" != "${content}" ]; then
        printf '%s\n' "${content}" > "${path}.tmp"
        chmod 0644 "${path}.tmp"
        mv "${path}.tmp" "${path}"
        echo "  wrote ${path}"
    else
        echo "  unchanged ${path}"
    fi
}

echo "=== NUC watchdog ==="
write "${UNIT}" "# Perfect Day (scripts/nuc/05-watchdog.sh): load the Intel chipset watchdog
# early in every boot, so systemd finds /dev/watchdog0 and feeds it. Ubuntu
# blacklists iTCO_wdt and modules-load.d obeys that; a modprobe by name does not.
[Unit]
Description=Load the Intel chipset watchdog (Perfect Day)
DefaultDependencies=no
After=systemd-modules-load.service
Before=sysinit.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/modprobe iTCO_wdt

[Install]
WantedBy=sysinit.target"

# What `systemctl enable` would do, written directly so it also works under PD_HOST_ROOT.
mkdir -p "$(dirname "${WANTS}")"
if [ "$(readlink "${WANTS}" 2>/dev/null)" != "/etc/systemd/system/${UNIT_NAME}" ]; then
    ln -sfn "/etc/systemd/system/${UNIT_NAME}" "${WANTS}"
    echo "  enabled ${UNIT_NAME}"
else
    echo "  unchanged ${WANTS}"
fi

if [ -e "${OLD_MOD}" ]; then
    rm -f "${OLD_MOD}"
    echo "  removed ${OLD_MOD} (the blacklist beat it)"
fi

write "${SYS}" "# Perfect Day (scripts/nuc/05-watchdog.sh): systemd feeds the hardware
# watchdog; 60 s without it and the chipset reboots the machine.
[Manager]
RuntimeWatchdogSec=60s"

write "${CTL}" "# Perfect Day (scripts/nuc/05-watchdog.sh): a hang ends in a reboot.
kernel.panic = 10
kernel.softlockup_panic = 1
kernel.hardlockup_panic = 1"

if [ "${APPLY}" != 1 ]; then
    echo "PD_WATCHDOG_APPLY=${APPLY}: files written, nothing applied."
    exit 0
fi

# The kernel layers first: they work even if the chipset timer turns out to be missing.
sysctl -q -p "${CTL}"
modprobe iTCO_wdt
if [ ! -e /dev/watchdog0 ]; then
    echo "ERROR: iTCO_wdt loaded but /dev/watchdog0 is missing; the hardware layer is off" >&2
    echo "  (the panic and lockup settings above are live)." >&2
    exit 1
fi
systemctl daemon-reload
systemctl daemon-reexec

echo "Now:"
sysctl kernel.panic kernel.softlockup_panic kernel.hardlockup_panic
systemctl show -p RuntimeWatchdogUSec
echo "Done."

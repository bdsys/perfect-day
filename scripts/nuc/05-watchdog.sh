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
#   3. The chipset's hardware watchdog (iTCO_wdt, which Ubuntu blacklists from
#      loading on its own) reboots the box when systemd stops feeding it for
#      60 s: the case where the kernel is too stuck to panic.
# A hung task (one waiting on a slow disk or the NAS) is deliberately not a
# panic: those are slow, not frozen, and a reboot would cut a backup short.
#
# It affects the whole machine, every service on it, not only Perfect Day.
# Undo: delete the three files below and reboot.
set -euo pipefail

ROOT="${PD_HOST_ROOT:-}"
APPLY="${PD_WATCHDOG_APPLY:-1}"

if [ "${APPLY}" = 1 ] && [ "$(id -u)" -ne 0 ]; then
    echo "ERROR: This script must be run as root (use sudo)." >&2
    exit 1
fi

MOD="${ROOT}/etc/modules-load.d/perfect-day-watchdog.conf"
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
write "${MOD}" "# Perfect Day (scripts/nuc/05-watchdog.sh): Intel chipset watchdog.
iTCO_wdt"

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
systemctl daemon-reexec

echo "Now:"
sysctl kernel.panic kernel.softlockup_panic kernel.hardlockup_panic
systemctl show -p RuntimeWatchdogUSec
echo "Done."

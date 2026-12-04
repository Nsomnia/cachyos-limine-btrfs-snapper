#!/usr/bin/env bash
# Read-only health check for the tuned install. Run on the installed system:
#   sudo ./optional/post-install-check.sh
# It changes nothing; it only prints state and warns about missing pieces.
set -uo pipefail

WARN=0
section() { printf '\n\033[1m== %s ==\033[0m\n' "$*"; }
ok()      { printf '  [ok]   %s\n' "$*"; }
warn()    { printf '  [warn] %s\n' "$*"; WARN=$((WARN + 1)); }
info()    { printf '  %s\n' "$*"; }
has()     { command -v "$1" >/dev/null 2>&1; }
unit_on() { systemctl is-enabled "$1" >/dev/null 2>&1; }

if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
    echo "Run with sudo (read-only checks need root)." >&2
    exit 1
fi

section "System"
info "$(grep PRETTY_NAME /etc/os-release | cut -d= -f2- | tr -d '\"') / $(uname -r)"

section "Kernel command line"
cmdline="$(cat /proc/cmdline)"
info "$cmdline"
for param in zswap.enabled=0 amd_pstate=active rootflags=subvol=@; do
    [[ $cmdline == *$param* ]] && ok "$param present" || warn "$param missing"
done

section "Mounts"
findmnt -no TARGET,SOURCE,FSTYPE,OPTIONS | grep -E 'btrfs|/boot' | sed 's/^/  /'
for mp in / /home /var/log /var/cache /opt; do
    findmnt -no OPTIONS "$mp" 2>/dev/null | grep -q 'subvol=' || warn "$mp has no subvol= option"
done

section "Btrfs subvolumes"
btrfs subvolume list / 2>/dev/null | awk '{print $NF}' | sed 's/^/  /'
btrfs subvolume list / 2>/dev/null | grep -q '@/.snapshots' \
    && ok "@/.snapshots subvolume exists" \
    || warn "@/.snapshots subvolume missing (Snapper will not work)"

section "Compression"
if has compsize; then
    compsize / 2>/dev/null | tail -1 | sed 's/^/  /'
else
    info "compsize not installed"
fi
info "$(awk '$2=="/" {print "root options: " $4}' /etc/fstab)"

section "Snapper"
if has snapper; then
    snapper -c root list 2>/dev/null | head -8 | sed 's/^/  /'
    grep -E '^(TIMELINE_CREATE|NUMBER_LIMIT|TIMELINE_LIMIT_HOURLY)=' /etc/snapper/configs/root 2>/dev/null | sed 's/^/  /'
else
    warn "snapper not installed"
fi
[[ -f /etc/cachyos/installation-snapshot ]] \
    && info "fresh-install snapshot: $(cat /etc/cachyos/installation-snapshot)" \
    || warn "no /etc/cachyos/installation-snapshot"

section "Limine"
if has limine-snapper-list; then
    limine-snapper-list 2>/dev/null | head -8 | sed 's/^/  /'
else
    warn "limine-snapper-list missing"
fi
grep -E 'ESP_PATH|RESTORE_METHOD|LIMIT_USAGE_PERCENT|ROOT_SUBVOLUME_PATH' \
    /etc/limine-snapper-sync.conf 2>/dev/null | sed 's/^/  /'
grep -E 'ENABLE_LIMINE_FALLBACK|UEFI_BOOT_ORDER' /etc/default/limine 2>/dev/null | sed 's/^/  /'
df -h /boot | sed 's/^/  /'

section "Timers / services"
for unit in snapper-timeline.timer snapper-cleanup.timer limine-snapper-sync.service \
            scx.service btrfs-scrub.timer fstrim.timer fwupd-refresh.timer \
            ananicy-cpp.service systemd-oomd.service nvidia-powerd.service; do
    if [[ ! -e /usr/lib/systemd/system/$unit && ! -e /etc/systemd/system/$unit ]]; then
        info "$unit not installed"
    elif unit_on "$unit"; then
        ok "$unit enabled"
    else
        warn "$unit not enabled"
    fi
done

section "sched_ext"
if [[ -f /sys/kernel/sched_ext/root/ops ]]; then
    info "active scheduler: $(cat /sys/kernel/sched_ext/root/ops)"
else
    info "no sched_ext scheduler active (kernel EEVDF)"
fi
[[ -f /etc/systemd/system/scx.service.d/10-cachy-tune.conf ]] \
    && info "scx drop-in present: $(tr '\n' ' ' </etc/systemd/system/scx.service.d/10-cachy-tune.conf)" \
    || warn "scx drop-in missing"

section "Swap / zram"
zramctl 2>/dev/null | sed 's/^/  /'
swapon --show 2>/dev/null | sed 's/^/  /'

section "Network tuning"
sysctl -n net.ipv4.tcp_congestion_control 2>/dev/null | sed 's/^/  congestion control: /'
sysctl -n net.core.default_qdisc 2>/dev/null | sed 's/^/  qdisc: /'

section "NVIDIA"
if has nvidia-smi; then
    nvidia-smi --query-gpu=name,driver_version --format=csv,noheader 2>/dev/null | sed 's/^/  /'
    ls /etc/modprobe.d/99-cachy-tune-nvidia.conf >/dev/null 2>&1 \
        && ok "nvidia modprobe drop-in present" \
        || warn "nvidia modprobe drop-in missing"
else
    info "nvidia-smi not installed"
fi

section "Summary"
if (( WARN == 0 )); then
    echo "  All checks passed."
else
    echo "  $WARN warning(s) — see above."
fi
exit 0

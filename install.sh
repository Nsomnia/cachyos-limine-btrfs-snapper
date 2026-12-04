#!/usr/bin/env bash
# =============================================================================
# cachyos-limine-btrfs-snapper -- live-ISO bootstrap
#
#   sudo ./install.sh              # patch /etc/calamares only (then start the
#                                  # installer however you like)
#   sudo ./install.sh --launch     # patch, then start Calamares
#   sudo ./install.sh --shim       # make the CachyOS Hello "Install" button use
#                                  # this tuned setup permanently (for this boot)
#   sudo ./install.sh --verify     # check that the tuned configs are in place
#   sudo ./install.sh --restore    # undo: restore the stock Calamares files
#
# Nothing here touches a disk. Only files in the live session are modified.
# =============================================================================
set -uo pipefail

REPO_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_DIR="${CONFIG_DIR:-/etc/calamares}"
BACKUP_ROOT="${BACKUP_ROOT:-/var/backups/cachy-tune}"
STOCK_SETTINGS="/usr/share/calamares/settings_online.conf"
INSTALLER_LOG="${INSTALLER_LOG:-/home/liveuser/cachy-install.log}"
SHIM="/usr/local/bin/calamares-online.sh"

MODE="apply"

usage() {
    sed -n '2,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

asroot() {
    if [[ ${EUID:-$(id -u)} -eq 0 ]]; then
        "$@"
    else
        sudo "$@"
    fi
}

need() {
    command -v "$1" >/dev/null 2>&1 || { echo "error: $1 is required" >&2; exit 1; }
}

case "${1:-}" in
    --apply)   MODE="apply" ;;
    --launch)  MODE="launch" ;;
    --shim)    MODE="shim" ;;
    --unshim)  MODE="unshim" ;;
    --verify)  MODE="verify" ;;
    --restore) MODE="restore" ;;
    -h|--help) usage; exit 0 ;;
    "")        MODE="apply" ;;
    *)         echo "unknown option: $1" >&2; usage; exit 2 ;;
esac

need python3
python3 -c 'import yaml' 2>/dev/null || {
    echo "error: PyYAML missing. Install it with: sudo pacman -S --needed python-yaml" >&2
    exit 1
}

backup_originals() {
    local stamp dir
    stamp="$(date +%Y%m%d-%H%M%S)"
    dir="$BACKUP_ROOT/$stamp"
    asroot mkdir -p "$dir"
    for f in \
        settings.conf \
        modules/partition.conf \
        modules/bootloader.conf \
        modules/packagechooser_bootloader.conf \
        modules/mount.conf \
        modules/netinstall.conf \
        modules/netinstall.yaml \
        modules/pacstrap.conf; do
        [[ -f "$CONFIG_DIR/$f" ]] || continue
        asroot mkdir -p "$dir/modules"
        asroot cp -a "$CONFIG_DIR/$f" "$dir/$f"
    done
    echo "$dir" | asroot tee "$BACKUP_ROOT/LATEST" >/dev/null
    echo "Backed up stock Calamares files to $dir"
}

apply_configs() {
    if [[ ! -f "$CONFIG_DIR/settings.conf" ]]; then
        asroot cp "$STOCK_SETTINGS" "$CONFIG_DIR/settings.conf"
        asroot chmod 644 "$CONFIG_DIR/settings.conf"
    fi
    backup_originals
    asroot python3 "$REPO_DIR/tools/patch-configs.py" \
        --config-dir "$CONFIG_DIR" \
        --repo-root "$REPO_DIR" \
        --print-summary
}

verify_configs() {
    python3 "$REPO_DIR/tools/patch-configs.py" --config-dir "$CONFIG_DIR" --check
    echo
    echo "Effective values:"
    python3 - "$CONFIG_DIR" <<'PY'
import sys, yaml, os
cfg = sys.argv[1]
m = os.path.join(cfg, "modules")
p = yaml.safe_load(open(os.path.join(m, "partition.conf")))
b = yaml.safe_load(open(os.path.join(m, "bootloader.conf")))
mo = yaml.safe_load(open(os.path.join(m, "mount.conf")))
print(f"  ESP: {p['efiSystemPartition']} ({p['efiSystemPartitionSize']}), preset: {p['initialPartitioningChoice']}")
print(f"  bootloader: {b['efiBootLoader']}")
print(f"  kernel params: {' '.join(b['kernelParams'])} (+ splash rw root= rootflags=subvol=@)")
print(f"  subvolumes: {', '.join(s['subvolume'] for s in mo['btrfsSubvolumes'])}")
for e in mo["mountOptions"]:
    if e["filesystem"] == "btrfs":
        print(f"  nvme options: {','.join(e['options'] + e['nvmeOptions'])}")
print(f"  post-install hook: {'present' if os.access(os.path.join(cfg,'scripts/cachy-tune'), os.X_OK) else 'MISSING'}")
PY
}

prep_live_environment() {
    # Mirrors /usr/local/bin/calamares-online.sh: refresh the keyrings and the
    # Calamares package before installing. The package reinstall is exactly why
    # the tuning patch has to be applied *after* this step, every single run.
    echo "Preparing live environment (keyring, mirrors, Calamares)..." | tee -a "$INSTALLER_LOG"

    asroot rm -rf /etc/pacman.d/gnupg || true
    asroot pacman -Sy --noconfirm archlinux-keyring cachyos-keyring 2>&1 | tee -a "$INSTALLER_LOG" || true
    asroot pacman-key --init 2>&1 | tee -a "$INSTALLER_LOG" || true
    asroot pacman-key --populate archlinux cachyos 2>&1 | tee -a "$INSTALLER_LOG" || true
    timedatectl set-ntp true 2>&1 | tee -a "$INSTALLER_LOG" || true
    asroot pacman -Sy --noconfirm cachyos-calamares cachyos-installer-libs 2>&1 | tee -a "$INSTALLER_LOG" || true

    # Same starting point the stock launcher uses. Any local settings.conf is
    # replaced here, then re-patched below.
    asroot cp "$STOCK_SETTINGS" "$CONFIG_DIR/settings.conf"
    asroot chmod 644 "$CONFIG_DIR/settings.conf"
}

launch_installer() {
    {
        echo "########## cachyos-limine-btrfs-snapper launcher"
        echo "########## Started (UTC): $(date -u '+%x %X')"
    } >>"$INSTALLER_LOG"
    inxi -F 2>/dev/null >>"$INSTALLER_LOG" || true

    # pkexec-wrapper forwards DISPLAY/WAYLAND/XAUTHORITY. It also works when
    # this script is already running as root (pkexec allows a root caller).
    exec pkexec-wrapper calamares -D6
}

install_shim() {
    if [[ ! -f "$SHIM" ]]; then
        echo "error: $SHIM not found; this is not the CachyOS live ISO" >&2
        exit 1
    fi
    if [[ ! -f "$SHIM.cachyos-orig" ]]; then
        asroot cp -a "$SHIM" "$SHIM.cachyos-orig"
        echo "Saved stock launcher to $SHIM.cachyos-orig"
    fi
    asroot tee "$SHIM" >/dev/null <<EOF
#!/bin/bash
# Generated by cachyos-limine-btrfs-snapper.
# Restores the stock CachyOS launcher with: sudo ./install.sh --unshim
REPO_DIR="$REPO_DIR"
exec bash "\$REPO_DIR/install.sh" --launch
EOF
    asroot chmod 755 "$SHIM"
    echo "CachyOS Hello / installer launcher now uses the tuned configuration."
}

uninstall_shim() {
    if [[ -f "$SHIM.cachyos-orig" ]]; then
        asroot mv -f "$SHIM.cachyos-orig" "$SHIM"
        echo "Restored the stock CachyOS launcher."
    else
        echo "No saved stock launcher found; nothing to restore."
    fi
}

restore_configs() {
    local latest
    latest="$(asroot cat "$BACKUP_ROOT/LATEST" 2>/dev/null || true)"
    if [[ -z "$latest" || ! -d "$latest" ]]; then
        echo "No backup found in $BACKUP_ROOT" >&2
        exit 1
    fi
    for f in settings.conf modules/partition.conf modules/bootloader.conf \
             modules/packagechooser_bootloader.conf modules/mount.conf \
             modules/netinstall.conf modules/netinstall.yaml modules/pacstrap.conf; do
        [[ -f "$latest/$f" ]] || continue
        asroot mkdir -p "$CONFIG_DIR/$(dirname "$f")"
        asroot cp -a "$latest/$f" "$CONFIG_DIR/$f"
    done
    asroot rm -f "$CONFIG_DIR/modules/shellprocess_cachy_tune.conf" \
                  "$CONFIG_DIR/scripts/cachy-tune"
    echo "Restored stock Calamares files from $latest"
}

case "$MODE" in
    apply)
        apply_configs
        ;;
    launch)
        prep_live_environment
        apply_configs
        echo "Starting Calamares with the tuned configuration..."
        launch_installer
        ;;
    verify)
        verify_configs
        ;;
    shim)
        apply_configs
        install_shim
        ;;
    unshim)
        uninstall_shim
        ;;
    restore)
        restore_configs
        ;;
esac

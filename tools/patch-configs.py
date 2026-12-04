#!/usr/bin/env python3
"""
patch-configs.py -- apply the cachyos-limine-btrfs-snapper tuning to a Calamares
configuration tree.

Why a patcher instead of shipping whole config files?
  * /etc/calamares/modules/*.conf are owned by the cachyos-calamares package and
    are NOT marked as backup files, so `pacman -S cachyos-calamares` (which the
    stock launcher runs on every start) restores the stock versions.
  * /etc/calamares/settings.conf is re-created from settings_online.conf by the
    launcher on every start.
  * CachyOS ISOs change over time; patching the files that are actually on the
    ISO survives ISO updates and package refreshes far better than replacing
    them with frozen copies.

Run it again at any time; every operation is idempotent.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.stderr.write("PyYAML is required (python-yaml)\n")
    raise

HEADER = (
    "# Patched by cachyos-limine-btrfs-snapper.\n"
    "# Re-apply with tools/patch-configs.py after any cachyos-calamares upgrade.\n"
)

ESP_SIZE = "8192M"
ESP_MOUNT = "/boot"

# Kernel parameters appended to the ones Calamares computes (root=, rootflags=,
# splash, rw are added automatically by the bootloader module).
#
#   zswap.enabled=0  : CachyOS enables zswap in-kernel *and* ships zram-generator.
#                      With zram backing swap, zswap would compress pages twice.
#   amd_pstate=active: Ryzen 7 8745HX (Zen 4). CachyOS kernels already default to
#                      active mode (CONFIG_X86_AMD_PSTATE_DEFAULT_MODE=3); keeping
#                      it explicit documents intent and survives kernel swaps.
#   nowatchdog       : already a CachyOS default; paired with kernel.nmi_watchdog=0.
KERNEL_PARAMS = ["quiet", "nowatchdog", "zswap.enabled=0", "amd_pstate=active"]

# Subvolumes on top of the CachyOS defaults. Anything that grows large, writes
# heavily or must stay out of root snapshots gets its own subvolume. This keeps
# `snapper` snapshots of /@ small and rollback fast.
EXTRA_SUBVOLUMES = [
    {"mountPoint": "/opt", "subvolume": "/@opt"},
    {"mountPoint": "/var/lib/docker", "subvolume": "/@docker"},
    {"mountPoint": "/var/lib/containers", "subvolume": "/@containers"},
    {"mountPoint": "/var/lib/libvirt/images", "subvolume": "/@libvirt"},
    {"mountPoint": "/var/lib/flatpak", "subvolume": "/@flatpak"},
]

PACKAGES_TUNING_GROUP = {
    "name": "Performance, Btrfs & snapshot tooling (tuned)",
    "description": (
        "Selected by default. sched_ext scheduler, Btrfs maintenance/scrub, "
        "snapshot and dedupe tooling, GPU/CPU monitoring, gaming performance tools."
    ),
    "hidden": False,
    "selected": True,
    "critical": True,
    "packages": [
        "gamemode",
        "mangohud",
        "duperemove",
        "compsize",
        "nvtop",
        "lm_sensors",
        "zstd",
    ],
}

PACSTRAP_EXTRA_PACKAGES = [
    "scx-scheds",
    "btrfsmaintenance",
    "kernel-modules-hook",  # keeps the running kernel usable if an update is interrupted
    "zstd",
]
PACSTRAP_EXTRA_FILES = ["/etc/calamares/scripts/cachy-tune"]

SHELLPROCESS_CONF = """\
# SPDX-FileCopyrightText: no
# SPDX-License-Identifier: CC0-1.0
#
# Runs the cachy-tune post-install tuning inside the target system, after the
# bootloader module and after bootloader-post-setup (which installs Limine,
# cachyos-snapper-support, snap-pac and regenerates the Limine entries).
#
# It intentionally runs BEFORE gucc@btrfs_snapshot so that the permanent
# "Fresh CachyOS Installation" snapshot contains the tuned system.
#
# A leading '-' on the cleanup command means a failure there never aborts the
# installation. The tuning script itself logs to /var/log/cachy-tune.log.
---
dontChroot: false
timeout: 3600
script:
    - command: "/etc/calamares/scripts/cachy-tune ${USER}"
      timeout: 3600
      verbose: true
    - "-rm -f /etc/calamares/scripts/cachy-tune"

i18n:
    name: "Tuning CachyOS (Btrfs + Limine + Snapper + performance)"
"""


def load_yaml(path):
    with open(path, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def save_yaml(path, data):
    tmp = path + ".cachy-tune.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(HEADER)
        yaml.safe_dump(
            data,
            fh,
            sort_keys=False,
            allow_unicode=True,
            default_flow_style=False,
            width=4096,
        )
    os.replace(tmp, path)


def require(path):
    if not os.path.isfile(path):
        raise SystemExit(f"missing Calamares config: {path}")


def patch_partition(config_dir):
    path = os.path.join(config_dir, "modules/partition.conf")
    require(path)
    data = load_yaml(path)

    data["efiSystemPartition"] = ESP_MOUNT
    data["efiSystemPartitionSize"] = ESP_SIZE
    data["defaultFileSystemType"] = "btrfs"
    data["defaultPartitionTableType"] = "gpt"
    data["initialPartitioningChoice"] = "erase"  # whole disk, Windows goes away
    data["initialSwapChoice"] = "none"  # zram handles swap
    data["alwaysShowPartitionLabels"] = True

    for override in data.get("bootloaderOverrides", []):
        if override.get("name") == "limine":
            override["efiSystemPartition"] = ESP_MOUNT
            override["efiSystemPartitionSize"] = ESP_SIZE
            override["defaultFileSystemType"] = "btrfs"

    save_yaml(path, data)


def patch_bootloader(config_dir):
    path = os.path.join(config_dir, "modules/bootloader.conf")
    require(path)
    data = load_yaml(path)

    data["efiBootLoader"] = "limine"
    data["kernelParams"] = list(KERNEL_PARAMS)
    data["installEFIFallback"] = True
    data["limineSplashLogo"] = "/usr/share/wallpapers/cachyos-wallpapers/limine-splash.png"

    save_yaml(path, data)


def patch_bootloader_chooser(config_dir):
    path = os.path.join(config_dir, "modules/packagechooser_bootloader.conf")
    require(path)
    data = load_yaml(path)

    limine = [item for item in data.get("items", []) if item.get("id") == "limine"]
    if not limine:
        raise SystemExit("packagechooser_bootloader.conf has no limine item")
    # The whole layout (ESP on /boot, Limine snapshot menu, limine-snapper-sync)
    # is Limine-specific. Offering GRUB here would silently produce a system
    # without snapshot boot support, so Limine is the only option.
    data["items"] = limine
    data["default"] = "limine"
    data["mode"] = "required"

    save_yaml(path, data)


def patch_mount(config_dir):
    path = os.path.join(config_dir, "modules/mount.conf")
    require(path)
    data = load_yaml(path)

    subvols = data.get("btrfsSubvolumes") or []
    by_mount = {s["mountPoint"]: s for s in subvols}
    for entry in EXTRA_SUBVOLUMES:
        by_mount.setdefault(entry["mountPoint"], dict(entry))

    order = [
        "/",
        "/home",
        "/root",
        "/srv",
        "/opt",
        "/var/cache",
        "/var/tmp",
        "/var/log",
        "/var/lib/docker",
        "/var/lib/containers",
        "/var/lib/libvirt/images",
        "/var/lib/flatpak",
    ]
    data["btrfsSubvolumes"] = [by_mount[mp] for mp in order if mp in by_mount]
    for entry in subvols:  # keep any layout additions from a newer ISO
        if entry["mountPoint"] not in order:
            data["btrfsSubvolumes"].append(entry)

    data["btrfsSwapSubvol"] = "/@swap"

    for entry in data.get("mountOptions", []):
        if entry.get("filesystem") != "btrfs":
            continue
        for key in ("hddOptions", "ssdOptions", "nvmeOptions"):
            opts = [
                o for o in entry.get(key, []) if not str(o).startswith("compress")
            ]
            opts.append("compress=zstd:9")  # installer-time default for every btrfs mount
            entry[key] = opts
        base = [o for o in entry.get("options", []) if not str(o).startswith("compress")]
        if "noatime" not in base:
            base.append("noatime")
        entry["options"] = base

    save_yaml(path, data)


def patch_netinstall(config_dir):
    conf_path = os.path.join(config_dir, "modules/netinstall.conf")
    require(conf_path)
    conf = load_yaml(conf_path)
    # The stock config fetches netinstall.yaml from GitHub first; that remote copy
    # would silently replace every package-group change below. Local file only.
    conf["groupsUrl"] = ["file:///etc/calamares/modules/netinstall.yaml"]
    conf["required"] = True
    save_yaml(conf_path, conf)

    yaml_path = os.path.join(config_dir, "modules/netinstall.yaml")
    require(yaml_path)
    groups = load_yaml(yaml_path) or []
    if not isinstance(groups, list):
        raise SystemExit("netinstall.yaml is not a list")

    groups = [g for g in groups if g.get("name") != PACKAGES_TUNING_GROUP["name"]]
    insert_at = 2 if len(groups) > 2 else len(groups)
    groups.insert(insert_at, dict(PACKAGES_TUNING_GROUP))
    save_yaml(yaml_path, groups)


def patch_pacstrap(config_dir):
    path = os.path.join(config_dir, "modules/pacstrap.conf")
    require(path)
    data = load_yaml(path)

    packages = data.setdefault("basePackages", [])
    for pkg in PACSTRAP_EXTRA_PACKAGES:
        if pkg not in packages:
            packages.append(pkg)

    files = data.setdefault("postInstallFiles", [])
    for entry in PACSTRAP_EXTRA_FILES:
        if entry not in files:
            files.append(entry)

    save_yaml(path, data)


def patch_settings(config_dir):
    path = os.path.join(config_dir, "settings.conf")
    if not os.path.isfile(path):
        # The stock launcher creates it from this file on every start; create it
        # now so a standalone `install.sh --apply` produces a complete tree.
        source = "/usr/share/calamares/settings_online.conf"
        if not os.path.isfile(source):
            raise SystemExit("settings.conf missing and no settings_online.conf")
        shutil.copy2(source, path)
        os.chmod(path, 0o644)

    data = load_yaml(path)

    instances = data.setdefault("instances", [])
    if not any(i.get("id") == "cachy_tune" for i in instances):
        instances.append(
            {
                "id": "cachy_tune",
                "module": "shellprocess",
                "config": "shellprocess_cachy_tune.conf",
            }
        )

    inserted = False
    for stage in data.get("sequence", []):
        if not isinstance(stage, dict) or "exec" not in stage:
            continue
        exec_list = stage["exec"]
        if "shellprocess" not in exec_list:
            continue
        exec_list[:] = [x for x in exec_list if x != "shellprocess@cachy_tune"]
        if "shellprocess" in exec_list:
            exec_list.insert(exec_list.index("shellprocess") + 1, "shellprocess@cachy_tune")
            inserted = True

    if not inserted:
        raise SystemExit("could not find the exec stage with 'shellprocess' in settings.conf")

    save_yaml(path, data)


def install_overlay_files(config_dir, repo_dir):
    overlay = os.path.join(repo_dir, "overlay/etc/calamares")
    dest_modules = os.path.join(config_dir, "modules")
    dest_scripts = os.path.join(config_dir, "scripts")
    os.makedirs(dest_modules, exist_ok=True)
    os.makedirs(dest_scripts, exist_ok=True)

    for name in sorted(os.listdir(os.path.join(overlay, "modules"))):
        src = os.path.join(overlay, "modules", name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(dest_modules, name))

    for name in sorted(os.listdir(os.path.join(overlay, "scripts"))):
        src = os.path.join(overlay, "scripts", name)
        if os.path.isfile(src):
            dest = os.path.join(dest_scripts, name)
            shutil.copy2(src, dest)
            os.chmod(dest, 0o755)


def verify(config_dir):
    """Assert the important values are in place; used by install.sh --verify."""
    problems = []

    def check(path, key, expected):
        try:
            data = load_yaml(path)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{path}: cannot parse: {exc}")
            return
        actual = data.get(key) if isinstance(data, dict) else None
        if actual != expected:
            problems.append(f"{path}: {key} is {actual!r}, expected {expected!r}")

    modules = os.path.join(config_dir, "modules")
    check(os.path.join(modules, "partition.conf"), "efiSystemPartition", ESP_MOUNT)
    check(os.path.join(modules, "partition.conf"), "efiSystemPartitionSize", ESP_SIZE)
    check(os.path.join(modules, "partition.conf"), "initialPartitioningChoice", "erase")
    check(os.path.join(modules, "bootloader.conf"), "efiBootLoader", "limine")
    check(os.path.join(modules, "bootloader.conf"), "kernelParams", KERNEL_PARAMS)

    mount = load_yaml(os.path.join(modules, "mount.conf"))
    mounts = {s["mountPoint"] for s in mount.get("btrfsSubvolumes", [])}
    for entry in EXTRA_SUBVOLUMES:
        if entry["mountPoint"] not in mounts:
            problems.append(f"mount.conf: missing subvolume {entry['mountPoint']}")
    for entry in mount.get("mountOptions", []):
        if entry.get("filesystem") == "btrfs":
            for key in ("hddOptions", "ssdOptions", "nvmeOptions"):
                if "compress=zstd:9" not in entry.get(key, []):
                    problems.append(f"mount.conf: btrfs {key} lacks compress=zstd:9")

    netinstall_conf = load_yaml(os.path.join(modules, "netinstall.conf"))
    if netinstall_conf.get("groupsUrl") != ["file:///etc/calamares/modules/netinstall.yaml"]:
        problems.append("netinstall.conf: groupsUrl still points at the network")

    groups = load_yaml(os.path.join(modules, "netinstall.yaml"))
    if not any(g.get("name") == PACKAGES_TUNING_GROUP["name"] for g in groups):
        problems.append("netinstall.yaml: tuning group missing")

    pacstrap = load_yaml(os.path.join(modules, "pacstrap.conf"))
    for pkg in PACSTRAP_EXTRA_PACKAGES:
        if pkg not in pacstrap.get("basePackages", []):
            problems.append(f"pacstrap.conf: missing base package {pkg}")
    for entry in PACSTRAP_EXTRA_FILES:
        if entry not in pacstrap.get("postInstallFiles", []):
            problems.append(f"pacstrap.conf: missing postInstallFile {entry}")

    settings = load_yaml(os.path.join(config_dir, "settings.conf"))
    if not any(i.get("id") == "cachy_tune" for i in settings.get("instances", [])):
        problems.append("settings.conf: cachy_tune instance missing")
    if not any(
        "shellprocess@cachy_tune" in stage.get("exec", [])
        for stage in settings.get("sequence", [])
        if isinstance(stage, dict)
    ):
        problems.append("settings.conf: cachy_tune is not in the exec sequence")

    chooser = load_yaml(os.path.join(modules, "packagechooser_bootloader.conf"))
    if [i.get("id") for i in chooser.get("items", [])] != ["limine"]:
        problems.append("packagechooser_bootloader.conf: only limine should be offered")

    script = os.path.join(config_dir, "scripts/cachy-tune")
    if not os.access(script, os.X_OK):
        problems.append(f"{script}: missing or not executable")

    if problems:
        print("VERIFY FAILED:")
        for problem in problems:
            print(f"  - {problem}")
        return 1

    print("VERIFY OK: all CachyOS tuned Calamares settings are in place.")
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config-dir", default="/etc/calamares")
    parser.add_argument("--repo-root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    parser.add_argument("--check", action="store_true", help="only verify, do not write")
    parser.add_argument("--print-summary", action="store_true")
    args = parser.parse_args()

    config_dir = os.path.abspath(args.config_dir)
    if not os.path.isdir(os.path.join(config_dir, "modules")):
        raise SystemExit(f"{config_dir}/modules does not exist")

    if args.check:
        return verify(config_dir)

    # Overlay files first: pacstrap's postInstallFiles points at the script, and
    # the custom shellprocess job config must exist before settings.conf uses it.
    install_overlay_files(config_dir, os.path.abspath(args.repo_root))
    patch_partition(config_dir)
    patch_bootloader(config_dir)
    patch_bootloader_chooser(config_dir)
    patch_mount(config_dir)
    patch_netinstall(config_dir)
    patch_pacstrap(config_dir)
    patch_settings(config_dir)

    rc = verify(config_dir)
    if rc == 0 and args.print_summary:
        print(f"Applied to {config_dir}")
        print(f"  ESP: {ESP_MOUNT} {ESP_SIZE}, btrfs root, erase-disk preselected")
        print(f"  Bootloader: limine, kernel params: {' '.join(KERNEL_PARAMS)}")
        print("  Btrfs: zstd:9 default, extra subvolumes for docker/podman/virt/flatpak/opt")
        print("  netinstall: local-only groups, tuning group selected")
        print("  post-install: /etc/calamares/scripts/cachy-tune wired into settings.conf")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())

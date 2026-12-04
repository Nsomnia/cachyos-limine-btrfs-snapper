# Repeat-install runbook

A copy-paste checklist for every attempt. The repository (not the live session)
is the source of truth: re-clone or `git pull` after each boot.

## 0. Before you erase anything

```bash
# on the old system, if it still boots
sudo strings /sys/firmware/acpi/tables/MSDM | tail -n 1   # Windows product key
```

* Copy off anything you need (documents, keys, browser profiles, game saves).
* Save BitLocker recovery keys if the drive is encrypted — after "Erase disk"
  they are useless anyway, but keep them for Windows reinstalls elsewhere.
* Write down the Wi-Fi password (the live ISO needs network for the install).
* Optional but recommended: `fwupdmgr get-updates` / `fwupdmgr update` from the
  live ISO, so the firmware and NVMe are current before the fresh install.

## 1. Boot the live ISO

Ventoy → CachyOS ISO → "CachyOS" (UEFI). Connect to Wi-Fi/Ethernet.

## 2. Apply the tuned installer

```bash
git clone https://github.com/Nsomnia/cachyos-limine-btrfs-snapper.git
cd cachyos-limine-btrfs-snapper
sudo ./install.sh --verify     # should fail before applying: expected
sudo ./install.sh --shim       # patch + wire up the CachyOS Hello button
```

`--shim` runs the same keyring/mirror preparation as the stock launcher plus the
patch, and leaves the stock launcher as `calamares-online.sh.cachyos-orig`.
If you prefer to see the Calamares log in a terminal, use
`sudo ./install.sh --launch` instead.

## 3. Installer choices

| Page | Choice |
| --- | --- |
| Bootloader | **Limine** (only option offered) |
| Partition | **Erase disk**, confirm the device is `nvme0n1` (~954 GB), Btrfs, swap none |
| Desktop | KDE Plasma (or whatever you want — the tuning is desktop-agnostic) |
| Packages | leave the preselected groups; the tuned group adds gaming/Btrfs tools |
| Users | your normal username; shell is switched to fish/zsh automatically |

The install takes longer than stock because the root filesystem is compressed at
zstd:9 and the initramfs is rebuilt twice with zstd -9. Do not cancel.

## 4. First boot checks

```bash
# from the repo, or copy optional/post-install-check.sh over first
sudo ./optional/post-install-check.sh
```

Minimum manual checks:

```bash
cat /proc/cmdline                    # expect zswap.enabled=0 amd_pstate=active
findmnt -no TARGET,SOURCE,FSTYPE,OPTIONS
sudo btrfs subvolume list /
sudo snapper -c root list
limine-snapper-list
systemctl status scx.service
zramctl
```

Then run a full upgrade — it should create snapshots and a new Limine entry:

```bash
sudo pacman -Syu
sudo snapper -c root list
limine-snapper-list
reboot
```

## 5. If something is wrong

* Boot the **Snapshots** menu entry and restore the `Fresh CachyOS Installation`
  snapshot, or the last pre-upgrade snapshot.
* Follow `docs/recovery.md` for chroot repair.

## 6. Making changes for the next attempt

| Want to change | Edit |
| --- | --- |
| partitions / ESP size / filesystem | `tools/patch-configs.py` (`ESP_SIZE`, `EXTRA_SUBVOLUMES`) |
| kernel parameters | `KERNEL_PARAMS` in `tools/patch-configs.py` |
| compression level | btrfs options in `patch_mount()` and the fstab map in `overlay/etc/calamares/scripts/cachy-tune` |
| post-install services/tuning | `overlay/etc/calamares/scripts/cachy-tune` |
| package groups | `PACKAGES_TUNING_GROUP` in `tools/patch-configs.py` |

After editing, test without an install:
`python3 tools/patch-configs.py --config-dir /tmp/testcal --repo-root .`
(copy `/etc/calamares` to `/tmp/testcal` first). Commit and push, then `git pull`
in the live session next time.

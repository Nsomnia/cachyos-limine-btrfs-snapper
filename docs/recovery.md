# Snapshots, rollback and recovery

Read this once on a working system so you know where things are before you need
them. All commands are on the **installed** system unless noted.

Snapshots are **not** a backup: they live on the same NVMe. Keep an external
backup for `/home` (see the end of this file).

## What exists

* `snapper -c root` snapshots subvolume `@` (the whole system, excluding
  `/home`, `/var/log` caches, containers etc. — see `docs/disk-layout.md`).
* `snap-pac` creates `pre`/`post` snapshot pairs around every pacman transaction.
* `snapper-timeline.timer` creates hourly snapshots; retention is 6 hourly /
  7 daily / 4 weekly.
* `limine-snapper-sync` copies the matching kernel + initramfs for each
  snapshot to the ESP and adds a **Snapshots** submenu to the Limine entry.
* The installer also creates a permanent snapshot named
  `Fresh CachyOS Installation` (`important=yes`, never auto-deleted). Its ID is
  recorded in `/etc/cachyos/installation-snapshot`.

Useful commands:

```bash
sudo snapper -c root list
limine-snapper-list          # only the snapshots that are bootable from Limine
limine-snapper-info          # versions, kernel verification status
df -h /boot                  # ESP usage: the limit is 80 %
```

## Boot into a snapshot

1. Reboot, and at the Limine menu open the CachyOS entry → **Snapshots**.
2. Pick a snapshot by ID/date. It boots **read-only** on top of an overlayfs
   (`sd-btrfs-overlayfs` hook).
3. A desktop notification offers **Restore now**. You can also run
   `sudo limine-snapper-restore` from that session.

Restoring uses `RESTORE_METHOD=replace`: a new subvolume is created from the
snapshot and swapped into place for `@`; `limine-snapper-sync` then adds a
`backup` entry so you can undo the restore. Your `/home`, containers, VMs and
logs are untouched (separate subvolumes).

If you do **not** want to restore, reboot back to the normal entry — the
read-only snapshot session changes nothing on disk.

## Chroot repair from the live ISO

Use this when the system does not boot but the disk is fine (bad kernel, broken
`limine.conf`, failed update, full ESP). Identify the partitions with `lsblk`;
on this install they are `nvme0n1p1` (ESP, FAT32) and `nvme0n1p2` (Btrfs).

```bash
sudo mount -o subvol=@ /dev/nvme0n1p2 /mnt
sudo mount /dev/nvme0n1p1 /mnt/boot
# optional, for a full desktop session:
# sudo mount -o subvol=@home /dev/nvme0n1p2 /mnt/home
sudo arch-chroot /mnt
```

Inside the chroot:

```bash
# rebuild initramfs and all Limine entries
mkinitcpio -P && limine-update

# if the ESP has no space, remove old snapshot entries first
limine-snapper-list          # note the IDs
limine-snapper-remove <ID>
df -h /boot

# reinstall the bootloader entry (also restores the UEFI fallback)
limine-install

# check the snapshot system
snapper -c root list
systemctl enable --now limine-snapper-sync.service snapper-timeline.timer
```

Exit, `sudo umount -R /mnt`, reboot.

## Bootloader lost after a firmware/Windows update

Limine is configured as the **UEFI fallback** loader
(`ENABLE_LIMINE_FALLBACK="yes"`), so the firmware's default boot path
(`EFI/BOOT/BOOTX64.EFI`) still starts Limine even if NVRAM entries are wiped.
If the menu does not appear, in the firmware boot menu choose the fallback
entry, then from the system:

```bash
sudo limine-install            # recreate the CachyOS UEFI entry (boot order first)
efibootmgr -v                  # inspect entries
```

## Limine menu problems

From the live ISO with the ESP mounted at `/mnt/boot`:

```bash
sudo less /mnt/boot/limine.conf       # hand-edited configs are the usual cause
sudo cp /mnt/boot/limine.conf.old /mnt/boot/limine.conf   # if a backup exists
```

`limine-update` writes `limine.conf.old` backups (at most every 6 hours by
default). Do not enable `ENABLE_ENROLL_LIMINE_CONFIG` unless you are comfortable
re-enrolling after every `limine.conf` edit — a mismatch prevents booting.

## ESP is full / snapshot menu stops updating

`limine-snapper-sync` refuses new snapshot entries at 80 % ESP usage (it sends a
notification). Fixes, from least destructive:

```bash
df -h /boot
limine-snapper-list
sudo limine-snapper-remove <ID>     # remove one old snapshot boot entry (and its files)
sudo snapper -c root delete <ID>    # delete the snapshot itself too, if wanted
```

Long-term options:

* lower `MAX_SNAPSHOT_ENTRIES` / raise `LIMIT_USAGE_PERCENT` in
  `/etc/limine-snapper-sync.conf` (raising the cap risks a restore running out
  of space),
* reduce Snapper retention (`TIMELINE_LIMIT_*`, `NUMBER_LIMIT`),
* remove unused kernel packages (`linux-cachyos-lts` if you never need it),
* grow the ESP. The ESP is partition 1; it can only grow into free space
  immediately after it. Because `/boot` holds kernels, do this from the live
  ISO: back up `/boot`, delete/recreate the ESP at 16 GiB with the same type
  (`EF00`), restore the files, then `sudo limine-install && sudo limine-update`.

## Snapshot pinning and cleanup

```bash
# mark a snapshot as never-auto-deleted
sudo snapper -c root modify --userdata important=yes <ID>
sudo snapper -c root list

# delete a specific snapshot (also removes its Limine entry)
sudo snapper -c root delete <ID>
```

`snapper-cleanup.timer` runs daily and applies `NUMBER_LIMIT` / timeline limits.
The `Fresh CachyOS Installation` snapshot is `important=yes` and is kept.

## Backups (do this)

Snapper protects against bad updates, not against a dead SSD, a stolen laptop,
or `rm -rf`. After the first boot:

```bash
sudo pacman -S --needed restic
# example: back up /home to an external disk
restic init --repo /run/media/$USER/BACKUP/restic
restic -r /run/media/$USER/BACKUP/restic backup /home/$USER
```

A simple btrfs-native alternative is `btrbk` (send/receive snapshots to an
external disk). Either way, keep at least one copy off the machine.

## Before wiping Windows (if you have not already)

The Windows product key is usually embedded in firmware and survives the wipe:

```bash
sudo strings /sys/firmware/acpi/tables/MSDM | tail -n 1
```

Save BitLocker recovery keys and any files you need **before** starting the
installer; "Erase disk" is irreversible.

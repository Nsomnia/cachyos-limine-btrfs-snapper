# CachyOS on Btrfs + Limine + Snapper, tuned for a Ryzen 7 8745HX / RTX 5060 laptop

This repository contains a small, idempotent overlay for the **CachyOS live ISO**
Calamares installer. It produces a Btrfs install with:

* **Limine** as the only bootloader, on an 8 GiB FAT32 ESP mounted at `/boot`
* **Snapper** rollback/boot-into-snapshot support wired through
  `limine-snapper-sync`, including hourly/daily/weekly timeline snapshots and
  automatic pacman pre/post snapshots
* **zstd:9** Btrfs compression for the system and home data (zstd:1/3 where
  higher levels are wasted), plus extra subvolumes for containers/VMs/Flatpak
* kernel parameters and services tuned for this exact hardware
* sched_ext (`scx_lavd --autopower`), BBR, zram-only swap (no double
  compression through zswap), Btrfs scrub timer, NVIDIA suspend/VRAM handling,
  and smaller initramfs images so more snapshot kernels fit on the ESP

It is written for repeat installs: run it again after any CachyOS ISO update.
Nothing in this repository partitions or formats a disk; it only reconfigures
the running live session.

Tested target ISO: **CachyOS 2026.11.23** (`calamares 3.4.1`,
`cachyos-calamares 3.4.2-8`, kernel `7.3.5-2-cachyos`).

Hardware profile used for the tuning decisions:

| Part | Detail |
| --- | --- |
| Machine | Lenovo `91DF007TCF`, UEFI |
| CPU | AMD Ryzen 7 8745HX (Zen 4, 8C/16T, 5.1 GHz boost) |
| GPU | NVIDIA RTX 5060 (GB206) + Radeon 610M iGPU (hybrid) |
| RAM | 16 GiB |
| Disk | 1 TB SK hynix NVMe, currently holding the stock Windows install |

---

## Quick start (live ISO, every boot)

```bash
# network up, then:
git clone https://github.com/Nsomnia/cachyos-limine-btrfs-snapper.git
cd cachyos-limine-btrfs-snapper
sudo ./install.sh --shim      # patch Calamares + make the CachyOS Hello
                              # "Install" button use the tuned setup
```

Then click **Install CachyOS** in CachyOS Hello. Alternatively launch directly:

```bash
sudo ./install.sh --launch    # does the keyring/mirror prep, patches, launches
```

Before clicking through, confirm on the partition page:

* **Erase disk** is preselected (`/dev/nvme0n1`) — this destroys Windows, as
  intended. Check the device name if anything else is plugged in.
* Bootloader page shows **Limine** only.
* Filesystem is **Btrfs**, swap **none** (zram provides swap).

After the install completes, read `docs/recovery.md` once before you need it.

## Why `--shim` exists (the "won't be overwritten" part)

`/usr/local/bin/calamares-online.sh`, the real installer entry point behind
CachyOS Hello, does three things that would silently undo an overlay:

1. `pacman -Sy cachyos-calamares` — reinstalls the package. The files in
   `/etc/calamares/modules/` are package-owned and are **not** marked as backup
   files, so every edit is restored to stock.
2. `cp /usr/share/calamares/settings_online.conf /etc/calamares/settings.conf`
   — replaces the module sequence.
3. it then `exec`s Calamares with no hook in between.

So a one-time copy into `/etc/calamares` is not enough. `install.sh` therefore:

* runs the same preparation the stock launcher runs (fresh keyring, package
  refresh, NTP, `settings_online.conf`),
* **then** applies `tools/patch-configs.py`, which patches whatever config tree
  is currently on disk (idempotent, survives ISO/package updates),
* and only then starts Calamares.

`--shim` installs a launcher that does exactly that. The stock launcher is kept
at `/usr/local/bin/calamares-online.sh.cachyos-orig` (`--unshim` restores it).

The tuning that must happen *inside the new system* is handled by an extra
Calamares `shellprocess` job (`shellprocess_cachy_tune.conf`) that is inserted
into the live `settings.conf` sequence right after `shellprocess` (the CachyOS
bootloader post-setup) and before `gucc@btrfs_snapshot`. That ordering means the
permanent "Fresh CachyOS Installation" snapshot already contains the tuned
system. Its script is copied into the target by the `pacstrap` module's
`postInstallFiles`, which this overlay also adds.

## What gets changed

### Installer configuration

| File | Change |
| --- | --- |
| `modules/partition.conf` | ESP at `/boot`, **8192M**, Btrfs default, GPT, Erase preselected, swap none |
| `modules/bootloader.conf` | Limine, UEFI fallback loader enabled, kernel params `quiet nowatchdog zswap.enabled=0 amd_pstate=active` |
| `modules/packagechooser_bootloader.conf` | Limine is the only offered bootloader (the snapshot layout is Limine-only) |
| `modules/mount.conf` | 12 Btrfs subvolumes, `compress=zstd:9` default, `noatime`, `@swap` reserved |
| `modules/netinstall.conf` | package groups load **only** from the local file (the remote GitHub copy would replace the edit) |
| `modules/netinstall.yaml` | new selected group: gamemode, mangohud, duperemove, compsize, nvtop, lm_sensors, zstd |
| `modules/pacstrap.conf` | adds `scx-scheds`, `btrfsmaintenance`, `kernel-modules-hook`, `zstd`; copies `cachy-tune` into the target |
| `settings.conf` | adds the `shellprocess@cachy_tune` job after bootloader post-setup |
| `modules/shellprocess_cachy_tune.conf` | new job definition |
| `scripts/cachy-tune` | the in-target tuning script (log: `/var/log/cachy-tune.log`) |

### Inside the installed system

* **Snapper**: `TIMELINE_CREATE=yes` with 6 hourly / 7 daily / 4 weekly kept,
  pacman pre/post snapshots limited to 5–30, `ALLOW_USERS=<you>`, ACL sync.
  `snapper-timeline.timer` and `snapper-cleanup.timer` enabled.
* **Limine snapshots**: `limine-snapper-sync` pointed at ESP `/boot`, root
  subvolume `/@`, snapshots `/@/.snapshots`, restore method `replace`, 80 % ESP
  usage cap. `limine-snapper-sync.service` enabled. `limine.conf` gets a
  `Snapshots` submenu; booting one shows a "Restore now" prompt.
* **Boot resilience**: `ENABLE_LIMINE_FALLBACK="yes"` and
  `UEFI_BOOT_ORDER=first`, so Windows/firmware updates that wipe NVRAM boot
  entries cannot leave the machine unbootable.
* **fstab**: per-subvolume compression — `zstd:9` for `/`, `/home`, `/root`,
  `/srv`, `/opt`; `zstd:3` for `/var/log`; `zstd:1` for `/var/cache`,
  `/var/tmp`, containers and Flatpak; `nodatacow` for libvirt images (CoW
  fragments disk images badly).
* **initramfs**: `zstd -9 -T0` via `/etc/mkinitcpio.conf.d/20-cachy-tune.conf`.
  Smaller images = more kernel versions and snapshots fit on the FAT32 ESP.
* **CPU scheduling**: `scx_lavd --autopower` via `scx.service`, so the scheduler
  follows the power-profiles-daemon profile (performance on AC, powersave on
  battery). ananicy-cpp is already enabled by `cachyos-settings`.
* **Swap**: `zswap.enabled=0` because CachyOS enables in-kernel zswap *and*
  ships zram-generator; with zram as the swap device, zswap would compress every
  page twice. zram (zstd, size = RAM, priority 100) stays as-is.
* **Network**: `tcp_bbr` + `fq` qdisc, TCP Fast Open.
* **NVIDIA**: `nvidia_drm.modeset=1 fbdev=1`,
  `NVreg_PreserveVideoMemoryAllocations=1`, temp path on `/var/tmp`, and the
  `nvidia-suspend/resume/hibernate` + `nvidia-powerd` services enabled. chwd
  still picks and installs the driver (open, PRIME profile on this laptop).
* **Maintenance**: `btrfs-scrub.timer` (monthly scrub), `fstrim.timer`,
  `fwupd-refresh.timer`, `plocate-updatedb.timer` enabled.

See `docs/tuning.md` for the rationale and how to turn each item off or change
it, `docs/disk-layout.md` for the exact layout, and `docs/recovery.md` for
snapshot rollback, ESP-full handling and chroot repair.

## Repository layout

```
install.sh                              live-session applier / launcher / shim
tools/patch-configs.py                  idempotent Calamares config patcher
overlay/etc/calamares/modules/          custom shellprocess job
overlay/etc/calamares/scripts/cachy-tune in-target tuning script
docs/disk-layout.md                     partitions, subvolumes, mount options
docs/tuning.md                          every tune, why, how to revert
docs/recovery.md                        rollback, snapshot boot, rescue
docs/reinstall-checklist.md             repeat-install runbook
optional/post-install-check.sh          read-only health check for the new system
```

## Requirements

Live ISO only, with the CachyOS repositories reachable (the stock launcher needs
this anyway). `python-yaml` is present on the ISO; the scripts use bash/python3
only. No permanent disk changes are made by this repository during setup.

## Caveats

* The tuned sequence is applied to `/etc/calamares` in the **live session**, so
  it is gone after reboot. Re-run `install.sh` on the next boot, or keep a copy
  of this repo on persistent storage.
* Limine is forced because `limine-snapper-sync` (the snapshot boot menu) only
  works with Limine on this CachyOS layout. Choosing GRUB would produce a system
  without snapshot boot entries.
* The ESP is 8 GiB. `limine-snapper-sync` refuses new snapshot entries at 80 %
  usage; see `docs/recovery.md` if the snapshot menu stops updating.
* This is a single-disk, no-encryption, no-hibernation layout. LUKS and
  hibernation notes are in `docs/disk-layout.md`.

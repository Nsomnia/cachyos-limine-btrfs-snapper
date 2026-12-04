# Tuning reference

Every item below is applied either by Calamares (installer config) or by
`/etc/calamares/scripts/cachy-tune` (inside the new system). Nothing here is a
benchmark claim; the "verify" commands are how you measure on your own machine.

CachyOS already ships a lot of tuning. This overlay only adds what CachyOS does
**not** do by default, or changes a default where this hardware/layout benefits.
Existing CachyOS defaults that were intentionally left alone:

* `ananicy-cpp` + `cachyos-ananicy-rules` (enabled by `cachyos-settings`)
* `systemd-oomd` (enabled by `cachyos-settings`)
* zram-generator: zstd, `zram-size = ram`, swap priority 100
* sysctl: `vm.swappiness=100`, `vm.page-cluster=0`, `vm.vfs_cache_pressure=50`,
  inotify/`max_map_count` limits, `kernel.nmi_watchdog=0`
* I/O schedulers (`none` for NVMe), PCI latency service, power-profiles-daemon
* `linux-cachyos` (BORE) + `linux-cachyos-lts` as fallback kernel

---

## Kernel command line

Written by the bootloader module into `/etc/default/limine`
(`KERNEL_CMDLINE[default]+=...`) and therefore into the generated Limine entries:

```
quiet nowatchdog zswap.enabled=0 amd_pstate=active splash rw root=UUID=... rootflags=subvol=@
```

| Parameter | Why |
| --- | --- |
| `zswap.enabled=0` | CachyOS kernels have `CONFIG_ZSWAP_DEFAULT_ON=y` **and** the distro ships zram. With zram as the swap device, zswap compresses the same pages a second time before writing them to zram. Disabling it removes that redundant CPU work. |
| `amd_pstate=active` | Zen 4 (8745HX). CachyOS already builds with `CONFIG_X86_AMD_PSTATE_DEFAULT_MODE=3` (active); explicit keeps the intent visible and safe across kernel changes. |
| `nowatchdog` | CachyOS default; pairs with `kernel.nmi_watchdog=0` from cachyos-settings/perf. |
| `quiet` | CachyOS default (Plymouth splash). |

Verify:

```bash
cat /proc/cmdline
cat /etc/default/limine
limine-list            # or: sudo limine-entry-tool --tree 2
```

Optional parameters, **not** enabled (copy into `/etc/default/limine`, then
`sudo limine-update`):

| Parameter | Effect | Tradeoff |
| --- | --- | --- |
| `split_lock_detect=off` | Removes split-lock SIGBUS/stalls, can help some Proton titles | Disables a DoS mitigation |
| `mitigations=off` | Largest CPU speedup on some workloads | Disables Spectre/Meltdown-class mitigations — not recommended for a daily laptop |
| `nvme_core.default_ps_max_latency_us=0` | Waits less on NVMe power states; can cure I/O stalls on some SSDs | Higher idle power draw |
| `preempt=full` | Forces full preemption (CachyOS is already full) | No benefit on this kernel |

## Btrfs compression

Installer default: `compress=zstd:9`; `cachy-tune` sets per-subvolume levels in
`/etc/fstab`:

* `zstd:9` — `/` (`@`), `/home`, `/root`, `/srv`, `/opt`
* `zstd:3` — `/var/log`
* `zstd:1` — `/var/cache`, `/var/tmp`, docker/containers/flatpak
* `nodatacow` — `/var/lib/libvirt/images` (CoW on disk images is pathological)

zstd:1 is the CachyOS NVMe default and is deliberately kept for caches and
container layers where data is already compressed or write-heavy.

To change after install, edit the options in `/etc/fstab`, then either reboot or
`sudo mount -o remount /` (each mount separately). Compression only applies to
**new writes**; defragmenting to recompress existing data is optional and
write-heavy:

```bash
# per-directory recompression, not for snapshots or VM images
sudo btrfs filesystem defragment -r -czstd:3 /home
```

Measure real compression:

```bash
sudo compsize /            # ratio per subvolume/directory
sudo btrfs filesystem du -s /var/log
```

## initramfs compression

`/etc/mkinitcpio.conf.d/20-cachy-tune.conf`:

```
COMPRESSION="zstd"
COMPRESSION_OPTIONS=(-9 -T0)
```

Rationale: with Limine + Snapper, every bootable snapshot keeps a copy of the
kernel and initramfs on the FAT32 ESP. zstd:9 shrinks those files (NVIDIA
initramfs are large) at the cost of build time only. `-T0` uses all 16 threads.
To revert to stock, delete that file and run `sudo limine-update`.

## Swap: zram only

zram is CachyOS's swap (`/usr/lib/systemd/zram-generator.conf`: zstd, size =
RAM, priority 100). No swap partition/file exists, so hibernation is not
available. `zswap.enabled=0` is the only change.

```bash
zramctl
swapon --show
```

## CPU scheduling: sched_ext

`scx-scheds` is installed; a drop-in selects the scheduler:

```
/etc/systemd/system/scx.service.d/10-cachy-tune.conf
[Service]
Environment=SCX_SCHEDULER=scx_lavd
Environment=SCX_FLAGS=--autopower
```

`scx_lavd` is latency-criticality aware and `--autopower` follows the active
power-profiles-daemon profile: performance when plugged in / performance mode,
powersave on battery. If `scx_lavd` fails to load, the kernel falls back to its
own EEVDF scheduler automatically.

```bash
systemctl status scx.service
scxcli get               # installed with scx-scheds
cat /sys/kernel/sched_ext/root/ops 2>/dev/null
```

Change scheduler: `sudo scxcli start scx_bpfland` (or edit the drop-in and
`sudo systemctl restart scx`). Remove the drop-in to use the packaged default.

## fstab / snapshots

See `docs/disk-layout.md` for the subvolume table.

## NVIDIA (RTX 5060 + Radeon 610M hybrid)

`chwd` (run by Calamares) detects the laptop chassis and installs the open
NVIDIA driver with the PRIME profile: `nvidia-utils`, `lib32-nvidia-utils`,
`nvidia-prime`, `switcheroo-control`, `nvidia-powerd`, plus the prebuilt
`linux-cachyos-nvidia-open` modules. This overlay adds:

```
/etc/modprobe.d/99-cachy-tune-nvidia.conf
options nvidia_drm modeset=1 fbdev=1
options nvidia NVreg_PreserveVideoMemoryAllocations=1
options nvidia NVreg_TemporaryFilePath=/var/tmp
```

and enables `nvidia-powerd`, `nvidia-suspend`, `nvidia-resume`,
`nvidia-hibernate`. Preserving VRAM across suspend stops GPU applications from
crashing after resume; the save file goes to btrfs `/var/tmp` because `/tmp` is
tmpfs on this install.

If suspend feels slow (writing up to 8 GiB of VRAM), remove the
`PreserveVideoMemoryAllocations` line and disable the three `nvidia-*` suspend
units instead.

```bash
nvidia-smi
systemctl status switcheroo-control
prime-run glxinfo -B | head
```

## Network

`/etc/sysctl.d/99-cachy-tune.conf` sets BBR + `fq` + TCP Fast Open;
`/etc/modules-load.d/cachy-tune.conf` loads `tcp_bbr` and `sch_fq` before sysctl
runs (both are modules in the CachyOS kernel).

```bash
sysctl net.ipv4.tcp_congestion_control net.core.default_qdisc
tc qdisc show dev wlan0
```

## Maintenance timers

| Unit | Schedule | Purpose |
| --- | --- | --- |
| `btrfs-scrub.timer` | monthly | verify checksums, repair from redundancy (single disk: detection) |
| `fstrim.timer` | weekly | TRIM (CachyOS enables this via Calamares) |
| `snapper-timeline.timer` | hourly | timeline snapshots |
| `snapper-cleanup.timer` | daily | apply Snapper retention |
| `limine-snapper-sync.service` | continuous | keep Limine snapshot entries in sync |
| `fwupd-refresh.timer` | daily | firmware metadata refresh |
| `plocate-updatedb.timer` | daily | `locate` database |

```bash
systemctl list-timers --all | grep -E 'btrfs|snapper|fstrim|fwupd|plocate'
sudo btrfs scrub status /
```

## Snapper retention

`/etc/snapper/configs/root` (from the CachyOS template, then tuned):

| Setting | Value |
| --- | --- |
| `TIMELINE_CREATE` | `yes` |
| `TIMELINE_LIMIT_HOURLY/DAILY/WEEKLY/MONTHLY/YEARLY` | 6 / 7 / 4 / 0 / 0 |
| `NUMBER_LIMIT` | `5-30` |
| `NUMBER_LIMIT_IMPORTANT` | `6-20` |
| `ALLOW_USERS` | your user |
| `SYNC_ACL` | `yes` |

`snap-pac` (installed with `cachyos-snapper-support`) creates pre/post snapshots
around every pacman transaction, so every package upgrade is bootable/rollbackable
from the Limine menu.

## What was deliberately not done

* `autodefrag` — hurts SSDs and snapshots.
* routine `btrfs balance` — unnecessary on a single-device filesystem and slow;
  only `btrfs-scrub.timer` is enabled.
* Btrfs quotas/qgroups for Snapper — CachyOS's template leaves `QGROUP=""`;
  enabling quotas adds overhead and is not needed for retention limits.
* `discard` mount option — `fstrim.timer` is safer than continuous TRIM.
* `earlyoom` — conflicts with the already-enabled `systemd-oomd`.
* TLP — conflicts with power-profiles-daemon, which CachyOS uses.
* `preload`/`prelockd` — no measurable benefit on NVMe and 16 GiB RAM.
* automatic `duperemove` — dedupe is installed as a tool but not scheduled;
  running it aggressively on live data can hurt more than it helps.

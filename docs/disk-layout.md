# Disk layout

Everything here is produced by Calamares' "Erase disk" mode with the patched
`partition.conf` / `mount.conf`. The existing Windows layout
(450M ESP + 16M MSR + 951.5G C: + 2G recovery) is destroyed.

## Partitions

| # | Size | Type | Mount | Notes |
| - | ---- | ---- | ----- | ----- |
| 1 | **8 GiB** | EFI System Partition, FAT32 | `/boot` | Kernels, initramfs, Limine, `limine.conf`, per-snapshot kernel copies |
| 2 | rest (~945 GiB) | Btrfs | `/` (subvolume `@`) | all subvolumes live here |

* GPT, UEFI only.
* No swap partition: CachyOS zram-generator provides a 16 GiB zram swap device
  (zstd, priority 100). `zswap.enabled=0` avoids compressing pages twice.
* The ESP is larger than the usual 512 MiB because with Limine + Snapper the
  **boot files live on the ESP** and `limine-snapper-sync` copies the kernel and
  initramfs for every bootable snapshot. Identical files are de-duplicated by
  hash, but NVIDIA initramfs images alone are 200–300 MiB per kernel version.
  8 GiB keeps the 80 % usage cap from ever being the limiting factor in normal
  use.

## Btrfs subvolumes

Created by the Calamares `mount` module before `pacstrap`:

| Mount point | Subvolume | fstab compression | Why it is separate |
| --- | --- | --- | --- |
| `/` | `/@` | `zstd:9` | root filesystem; the only thing Snapper snapshots |
| `/home` | `/@home` | `zstd:9` | user data; excluded from root snapshots |
| `/root` | `/@root` | `zstd:9` | root's home; 0750 |
| `/srv` | `/@srv` | `zstd:9` | services data |
| `/opt` | `/@opt` | `zstd:9` | third-party/game installs |
| `/var/cache` | `/@cache` | `zstd:1` | pacman/pkg caches: already compressed, low CPU cost |
| `/var/tmp` | `/@tmp` | `zstd:1` | large temp files, not worth zstd:9 |
| `/var/log` | `/@log` | `zstd:3` | logs compress well, written constantly |
| `/var/lib/docker` | `/@docker` | `zstd:1` | container layers: excluded from root snapshots |
| `/var/lib/containers` | `/@containers` | `zstd:1` | podman |
| `/var/lib/libvirt/images` | `/@libvirt` | `nodatacow` | VM disk images must not be CoW (heavy fragmentation) |
| `/var/lib/flatpak` | `/@flatpak` | `zstd:1` | large immutable runtimes, excluded from snapshots |
| `/.snapshots` | `/@/.snapshots` | inherited | created by `snapper create-config`; nested under `@`, so it is **not** included in snapshots |

`/@swap` is reserved in `mount.conf` for a future btrfs swap file. Nothing is
created for it in this install.

Why separate subvolumes matter for rollback: a Btrfs snapshot of `@` excludes
nested subvolumes. Keeping caches, containers, VMs, logs and `/home` outside `@`
means a root snapshot is small and a rollback does not touch your files or
re-download your containers.

## fstab mount options

The installer writes `defaults,noatime,compress=zstd:9` for every Btrfs mount;
`cachy-tune` then rewrites the per-subvolume compression shown above. The ESP
uses `defaults,umask=0077`.

`noatime` avoids a metadata write per file read (default on CachyOS).
`compress=zstd:9` was chosen over the CachyOS NVMe default of `zstd:1` for
storage efficiency on this 1 TB device; the Zen 4 cores compress fast enough
that the install and pacman feel unaffected. If you prefer faster writes, lower
the levels — see `docs/tuning.md`.

## Verify after first boot

```bash
findmnt -no TARGET,SOURCE,FSTYPE,OPTIONS
sudo btrfs subvolume list /
sudo snapper -c root list
sudo compsize /            # install "compsize" (included in the tuned group)
```

Expected: each mount shows its own `subvol=/@...` and compression level, and
`@/.snapshots` is listed as a separate subvolume.

## If you want a different layout later

* **Encryption**: set the LUKS option on the partition page. Limine + LUKS2 is
  supported by CachyOS (`luksGeneration: luks2`), but snapshot boot entries then
  include a boot-time passphrase prompt. Not configured here.
* **Hibernation**: needs a swap area ≥ RAM. Calamares can create a swap *file*
  (which lands on `/swap` + `/@swap`); Limine also needs `resume=UUID=...` and
  `resume_offset=...` for a swap file. Not configured here — zram only.
* **Dual boot**: do not use "Erase disk". You would need to keep Windows' ESP
  and enlarge it to hold Linux kernels, or use a separate 8 GiB ESP at `/boot`
  plus manual partitioning. This repo assumes the whole disk is Linux.

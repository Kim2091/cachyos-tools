# M0 spike results (2026-12-09)

Machine: CachyOS, kernel 7.3.7-2-cachyos, Python 3.14.10, regex 2026.11.30, PySide6 6.12.1.
Home filesystem: btrfs on NVMe (`/dev/nvme1n1p6`, subvolume `@home`). `$TMPDIR`: tmpfs.

## (a) ctypes wrappers

`engine/sysops.py`: `renameat2`, `statx` (256-byte struct, size asserted), `fallocate64` with
`FALLOC_FL_KEEP_SIZE`, `FS_IOC_GETFLAGS`. `tests/unit/test_sysops.py` passes on tmpfs and on
the home btrfs: `EEXIST` with the target untouched (inode, mode, size, mtime, content) for an
existing file, directory, symlink and a second hard link to the source's own inode.

Findings that changed code:
- `os.listdir(fd)` / `os.scandir(fd)` continue from the descriptor's current offset. A second
  listing through the same fd returned **nothing** on btrfs (tmpfs happened to work).
  `sysops.list_dir` rewinds with `lseek(fd, 0)` first; the test lists twice on both filesystems.
- On btrfs, `st_dev` of a file (per-subvolume anonymous device, `0:38` here) does **not** match
  the `maj:min` of the mount in `/proc/self/mountinfo` (`0:36`). Mounts must be matched by
  `statx` `stx_mnt_id`, not by device number. (Applies to `fsinfo` in M1.)
- `fsync` on an `O_PATH` directory descriptor fails with `EBADF` (test documents it).

## (b) strace

```
renameat2(3, "a", 3, "c", RENAME_NOREPLACE) = 0
renameat2(3, "c", 3, "b", RENAME_NOREPLACE) = -1 EEXIST (File exists)
```
glibc passes the call and the flag straight to the kernel.

## (c) Measurements 1-7 on tmpfs and the home filesystem

Probe: `tests/fsmatrix/probe.py` (standalone, ctypes only). Results:
`tests/fsmatrix/results/m0-local/{tmpfs,btrfs}.json`, summary below.

| | tmpfs | btrfs (home) |
|---|---|---|
| 1 no-replace onto file/dir/hard link/symlink | EEXIST, target intact (all four) | EEXIST, target intact (all four) |
| 2 free name | ok, old name gone | ok, old name gone |
| 3 case | sensitive, flags 0 | sensitive, flags 0 |
| 4 inode stability | n/a (no remount with contents) | **not measured** (needs remount: Tier D) |
| 5 names | NAME_MAX 255 bytes; everything else stored exactly | same |
| 6 directory fsync | ok | ok |
| 7 volume id | no UUID; f_fsid `1a4c8347209c1d2b` | UUID `4a1c5707-...`; f_fsid per subvolume (`/`: `...e032`, `/home`: `...e033`) |

Allowlist after M0: `tmpfs` (STRONG), `btrfs` (**WEAK until measurement 4 is done**, the safe side).

## (d) Rootless casefold tmpfs (Tier C)

Works: `unshare -Urm`, `mount -t tmpfs -o casefold`, `chattr +F` on an empty directory.
`FS_IOC_GETFLAGS` reports `FS_CASEFOLD_FL`; looking up `foo.txt` finds `Foo.TXT`.
**A direct case-only rename `Foo.TXT -> foo.txt` with `RENAME_NOREPLACE` fails with `EEXIST`**
and leaves the name unchanged, which confirms that case-only renames must go through a
temporary name (PLAN §5.4). Tier C tests can run in `make check` (no sudo).

## (e) Sync cost on the home disk (NVMe, btrfs, 300 samples)

| Operation | Per call | 100k steps |
|---|---|---|
| append + `fdatasync` | 0.38 ms | ~38 s |
| rename + directory `fsync` | 0.56 ms | ~56 s |
| bare rename | 10 µs | ~1 s |

Even the strict protocol on every step stays within the 60 s target here; the fast protocol
(PLAN §5.10) matters for HDDs and large batches.

## (f) Graphemes and regex timeout

`regex` `\X` splits `é` (e + combining acute), `👩🏽‍💻`, `🇳🇦`, Hangul syllables into single
clusters. `timeout=` works: `(a|aa)+c` on 40 `a` raises `TimeoutError` after 50 ms. The module
handles some classic catastrophic patterns (`(x+x+)+y`) quickly, so tests use `(a|aa)+c`.
The replacement syntax supports `\1` and `\g<1>` but not `$1`, `${name}` or `\U...\E`
(as the review said): M2 needs its own template parser.

## (g) Volume UUID discovery

`/proc/self/mountinfo` entry found via `stx_mnt_id`; its source `/dev/nvme1n1p6` resolves to
the same device as `/dev/disk/by-uuid/4a1c5707-a2ae-4192-80db-e3f091e9a0a0`. No user file is
opened. tmpfs has no source device and therefore no UUID.

## Observed on this machine (for the Tier D run and later tests)

- `/mnt/wd4tb` is NTFS mounted **read-only** with the kernel `ntfs3` driver.
- `/run/media/user/Ventoy` is exFAT (a USB stick).
- `mkfs.ntfs` is not installed: on CachyOS it is in the `ntfsprogs` package, not `ntfs-3g`.
  Without it the probe reports ntfs3 as "not measured" (so it stays refused).

## Tier D probe run by the user (2026-12-09, `tests/fsmatrix/results/20261209T011951Z/`)

All eight filesystems: `RENAME_NOREPLACE` onto an existing file and directory gives `EEXIST`
with the target intact; onto a free name succeeds; directory `fsync` works. Clean exit: all
mounts and loop devices removed.

| fs | identity (m4) | case | names (m5) | volume id (m7) |
|---|---|---|---|---|
| ext4 | stable -> STRONG | sensitive; casefold dir folds, direct case-only rename EEXIST | exact | UUID |
| xfs | STRONG | sensitive | exact | UUID; f_fsid from device number |
| f2fs | STRONG | sensitive | exact | UUID; f_fsid from device number |
| btrfs (2 subvolumes) | STRONG | sensitive | exact | one UUID; f_fsid differs per subvolume |
| ntfs3 | STRONG | **lookup sensitive under Linux** | `:` rejected; `\`, `?`, trailing dot/space accepted (no `windows_names` in the test mount) | serial |
| vfat (2 images) | **changes on drop_caches and remount** -> WEAK | insensitive (FS_CASEFOLD_FL reported), case-only rename EEXIST | `: \ ?` and trailing space EINVAL; **trailing dot silently dropped**; 255 multibyte chars accepted (limit is UTF-16 units) | serials differ between the two images |
| exfat | changes -> WEAK | insensitive, case-only rename EEXIST | `: \ ?` EINVAL; **trailing dot silently dropped** | serial |

Hard links and symlinks are refused with EPERM on vfat/exfat (expected).

"""Filesystem types measured to honour RENAME_NOREPLACE (PLAN §5.5). Data only.

Rules:
- A type that is not in ALLOWLIST is refused, whatever it is. There is no override.
- Every entry cites committed measurement files (paths relative to the repository root);
  tests/structural checks that they exist.
- ``identity`` is STRONG only when inode numbers were measured stable across a cache drop and a
  remount (measurement 4). Until then the entry is WEAK, which is always the safe side: more
  strict journaling, undo needs an acknowledgement.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FsEntry:
    fstype: str
    identity: str            # "STRONG" | "WEAK"
    name_rules: str          # "POSIX" | "WINDOWS"
    default_case_rule: str   # used only when the per-directory procedure cannot decide (PLAN §5.2 step 4)
    journaled: bool          # False -> ACK warning about power cuts / unplugging
    evidence: tuple[str, ...]
    notes: str = ""


ALLOWLIST: dict[str, FsEntry] = {
    "tmpfs": FsEntry(
        fstype="tmpfs",
        identity="STRONG",  # cannot be remounted with its contents; within a mount inodes are fixed
        name_rules="POSIX",
        default_case_rule="SENSITIVE",
        journaled=True,  # in memory: no on-disk tearing; contents vanish at unmount anyway
        evidence=("tests/fsmatrix/results/m0-local/tmpfs.json",),
        notes="No volume UUID: undo and recovery do not survive a remount (the contents would be gone).",
    ),
    "btrfs": FsEntry(
        fstype="btrfs",
        identity="STRONG",
        name_rules="POSIX",
        default_case_rule="SENSITIVE",
        journaled=True,
        evidence=("tests/fsmatrix/results/m0-local/btrfs.json",) + ("tests/fsmatrix/results/20261209T011951Z/btrfs-sv1.json", "tests/fsmatrix/results/20261209T011951Z/btrfs-sv2.json", "tests/fsmatrix/results/20261209T011951Z/btrfs.dropcaches.json", "tests/fsmatrix/results/20261209T011951Z/btrfs.remount.json",),
        notes="f_fsid differs per subvolume (measured on the home fs and on a two-subvolume image).",
    ),
    "ext4": FsEntry(
        fstype="ext4",
        identity="STRONG",
        name_rules="POSIX",
        default_case_rule="SENSITIVE",  # casefold directories are detected per directory (FS_CASEFOLD_FL)
        journaled=True,
        evidence=("tests/fsmatrix/results/20261209T011951Z/ext4.json", "tests/fsmatrix/results/20261209T011951Z/ext4.dropcaches.json", "tests/fsmatrix/results/20261209T011951Z/ext4.remount.json", "tests/fsmatrix/results/20261209T011951Z/ext4-casefold.json",),
        notes="Casefold directory: lookup folds case and a direct case-only rename gives EEXIST.",
    ),
    "xfs": FsEntry(
        fstype="xfs",
        identity="STRONG",
        name_rules="POSIX",
        default_case_rule="UNKNOWN",  # the ascii-ci format variant sets no flag
        journaled=True,
        evidence=("tests/fsmatrix/results/20261209T011951Z/xfs.json", "tests/fsmatrix/results/20261209T011951Z/xfs.dropcaches.json", "tests/fsmatrix/results/20261209T011951Z/xfs.remount.json",),
        notes="f_fsid is derived from the device number: volume identity relies on the UUID.",
    ),
    "f2fs": FsEntry(
        fstype="f2fs",
        identity="STRONG",
        name_rules="POSIX",
        default_case_rule="SENSITIVE",
        journaled=True,
        evidence=("tests/fsmatrix/results/20261209T011951Z/f2fs.json", "tests/fsmatrix/results/20261209T011951Z/f2fs.dropcaches.json", "tests/fsmatrix/results/20261209T011951Z/f2fs.remount.json",),
        notes="f_fsid is derived from the device number: volume identity relies on the UUID.",
    ),
    "ntfs3": FsEntry(
        fstype="ntfs3",
        identity="STRONG",
        name_rules="WINDOWS",  # ntfs3 without windows_names accepts names Windows cannot open
        default_case_rule="INSENSITIVE",  # Linux lookup is case-sensitive, but Windows is not: fail closed
        journaled=True,
        evidence=("tests/fsmatrix/results/20261209T011951Z/ntfs3.json", "tests/fsmatrix/results/20261209T011951Z/ntfs3.dropcaches.json", "tests/fsmatrix/results/20261209T011951Z/ntfs3.remount.json",),
        notes="Measured: lookup case-sensitive under Linux; ':' rejected; '\\', '?', trailing dot/space accepted unless mounted with windows_names.",
    ),
    "vfat": FsEntry(
        fstype="vfat",
        identity="WEAK",  # inode numbers change after a cache drop and a remount (measured)
        name_rules="WINDOWS",
        default_case_rule="INSENSITIVE",
        journaled=False,
        evidence=("tests/fsmatrix/results/20261209T011951Z/vfat-A.json", "tests/fsmatrix/results/20261209T011951Z/vfat-B.json", "tests/fsmatrix/results/20261209T011951Z/vfat.dropcaches.json", "tests/fsmatrix/results/20261209T011951Z/vfat.remount.json",),
        notes="A trailing dot is silently dropped (create succeeds, stored name differs). Name length limit is 255 UTF-16 units. Two images at one mount point have different volume serials.",
    ),
    "exfat": FsEntry(
        fstype="exfat",
        identity="WEAK",  # inode numbers change after a cache drop and a remount (measured)
        name_rules="WINDOWS",
        default_case_rule="INSENSITIVE",
        journaled=False,
        evidence=("tests/fsmatrix/results/20261209T011951Z/exfat.json", "tests/fsmatrix/results/20261209T011951Z/exfat.dropcaches.json", "tests/fsmatrix/results/20261209T011951Z/exfat.remount.json",),
        notes="A trailing dot is silently dropped. Name length limit is 255 UTF-16 units.",
    ),
}

# Types with a known reason for refusal; anything else gets the generic "not tested" reason.
REFUSAL_REASONS: dict[str, str] = {
    "msdos": "8.3 short names break temporary names and exact name checks",
    "nfs": "network filesystems cannot guarantee that a rename never overwrites",
    "nfs4": "network filesystems cannot guarantee that a rename never overwrites",
    "cifs": "network filesystems cannot guarantee that a rename never overwrites",
    "smb3": "network filesystems cannot guarantee that a rename never overwrites",
    "9p": "network filesystems cannot guarantee that a rename never overwrites",
    "fuseblk": "FUSE filesystems may ignore the no-overwrite flag; for NTFS, mount the drive with the kernel ntfs3 driver",
    "overlay": "overlay filesystems do not rename directories reliably",
    "ecryptfs": "stacked encrypted filesystems are not supported",
}


def refusal_reason(fstype: str) -> str:
    if fstype in REFUSAL_REASONS:
        return REFUSAL_REASONS[fstype]
    if fstype.startswith("fuse."):
        return "FUSE filesystems may ignore the no-overwrite flag"
    return f"this filesystem type ({fstype}) has not been tested with Batch Name Edit"

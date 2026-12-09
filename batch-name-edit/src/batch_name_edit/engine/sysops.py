"""Thin ctypes layer over the Linux calls the engine needs.

This is the ONLY module that may change a user's file, and the only change it can make is
``rename_noreplace``: ``renameat2(dirfd, old, dirfd, new, RENAME_NOREPLACE)``.
No unlink, no plain rename, no RENAME_EXCHANGE, no writes, no reads of file contents.

Everything else here only inspects: statx, readlinkat, directory listing, inode flags,
plus fsync/fallocate, which the journal uses on the app's own files.
"""

from __future__ import annotations

import ctypes
import errno as _errno
import os
from dataclasses import dataclass

_libc = ctypes.CDLL("libc.so.6", use_errno=True)

# --- constants (Linux UAPI; x86_64 and aarch64 share these values) -----------------------
AT_FDCWD = -100
AT_SYMLINK_NOFOLLOW = 0x100
AT_EMPTY_PATH = 0x1000
AT_NO_AUTOMOUNT = 0x800
AT_STATX_SYNC_AS_STAT = 0x0000

RENAME_NOREPLACE = 1 << 0  # the only flag this program ever passes to renameat2

STATX_TYPE = 0x0001
STATX_MODE = 0x0002
STATX_NLINK = 0x0004
STATX_UID = 0x0008
STATX_GID = 0x0010
STATX_ATIME = 0x0020
STATX_MTIME = 0x0040
STATX_CTIME = 0x0080
STATX_INO = 0x0100
STATX_SIZE = 0x0200
STATX_BLOCKS = 0x0400
STATX_BASIC_STATS = 0x07FF
STATX_BTIME = 0x0800
STATX_MNT_ID = 0x1000

STATX_ATTR_IMMUTABLE = 0x00000010
STATX_ATTR_APPEND = 0x00000020
STATX_ATTR_AUTOMOUNT = 0x00001000
STATX_ATTR_MOUNT_ROOT = 0x00002000

FALLOC_FL_KEEP_SIZE = 0x01

FS_IMMUTABLE_FL = 0x00000010
FS_APPEND_FL = 0x00000020
FS_CASEFOLD_FL = 0x40000000


def _IOR(type_char: str, nr: int, size: int) -> int:
    # asm-generic ioctl encoding (x86_64, aarch64, riscv64)
    _IOC_READ = 2
    return (_IOC_READ << 30) | (size << 16) | (ord(type_char) << 8) | nr


FS_IOC_GETFLAGS = _IOR("f", 1, ctypes.sizeof(ctypes.c_long))

# Directory descriptors are opened like this everywhere. Never O_PATH: fsync, getdents
# and ioctl all fail with EBADF on O_PATH descriptors.
DIR_OPEN_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC

# --- statx --------------------------------------------------------------------------------


class _StatxTimestamp(ctypes.Structure):
    _fields_ = [("tv_sec", ctypes.c_int64), ("tv_nsec", ctypes.c_uint32), ("_res", ctypes.c_int32)]


class _Statx(ctypes.Structure):
    _fields_ = [
        ("stx_mask", ctypes.c_uint32),
        ("stx_blksize", ctypes.c_uint32),
        ("stx_attributes", ctypes.c_uint64),
        ("stx_nlink", ctypes.c_uint32),
        ("stx_uid", ctypes.c_uint32),
        ("stx_gid", ctypes.c_uint32),
        ("stx_mode", ctypes.c_uint16),
        ("_spare0", ctypes.c_uint16),
        ("stx_ino", ctypes.c_uint64),
        ("stx_size", ctypes.c_uint64),
        ("stx_blocks", ctypes.c_uint64),
        ("stx_attributes_mask", ctypes.c_uint64),
        ("stx_atime", _StatxTimestamp),
        ("stx_btime", _StatxTimestamp),
        ("stx_ctime", _StatxTimestamp),
        ("stx_mtime", _StatxTimestamp),
        ("stx_rdev_major", ctypes.c_uint32),
        ("stx_rdev_minor", ctypes.c_uint32),
        ("stx_dev_major", ctypes.c_uint32),
        ("stx_dev_minor", ctypes.c_uint32),
        ("stx_mnt_id", ctypes.c_uint64),
        ("_tail", ctypes.c_uint8 * 104),  # dio alignment fields and spare space up to 256 bytes
    ]


assert ctypes.sizeof(_Statx) == 256, ctypes.sizeof(_Statx)

_statx = _libc.statx
_statx.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_uint, ctypes.POINTER(_Statx)]
_statx.restype = ctypes.c_int

_renameat2 = _libc.renameat2
_renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
_renameat2.restype = ctypes.c_int

_fallocate = _libc.fallocate64
_fallocate.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int64, ctypes.c_int64]
_fallocate.restype = ctypes.c_int

_ioctl = _libc.ioctl
_ioctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_void_p]
_ioctl.restype = ctypes.c_int


@dataclass(frozen=True)
class Stat:
    """The subset of statx this program uses. Times are nanoseconds since the epoch."""

    mode: int
    ino: int
    dev: int  # os.makedev(major, minor), comparable with os.stat().st_dev
    nlink: int
    uid: int
    gid: int
    size: int
    mtime_ns: int
    atime_ns: int
    ctime_ns: int
    btime_ns: int | None
    mnt_id: int | None
    attributes: int
    attributes_mask: int

    @property
    def is_dir(self) -> bool:
        return (self.mode & 0o170000) == 0o040000

    @property
    def is_reg(self) -> bool:
        return (self.mode & 0o170000) == 0o100000

    @property
    def is_symlink(self) -> bool:
        return (self.mode & 0o170000) == 0o120000

    @property
    def immutable(self) -> bool:
        return bool(self.attributes & STATX_ATTR_IMMUTABLE)

    @property
    def append_only(self) -> bool:
        return bool(self.attributes & STATX_ATTR_APPEND)

    @property
    def is_mount_root(self) -> bool | None:
        if not self.attributes_mask & STATX_ATTR_MOUNT_ROOT:
            return None
        return bool(self.attributes & STATX_ATTR_MOUNT_ROOT)


def _ts(t: _StatxTimestamp) -> int:
    return t.tv_sec * 1_000_000_000 + t.tv_nsec


def _raise_errno(what: str, name: bytes | None = None) -> None:
    e = ctypes.get_errno()
    raise OSError(e, f"{what}: {os.strerror(e)}", None if name is None else os.fsdecode(name))


def statx(dirfd: int, name: bytes) -> Stat:
    """statx relative to dirfd. Never follows a symlink, never triggers an automount.

    ``name == b""`` stats ``dirfd`` itself.
    """
    if not isinstance(name, bytes):
        raise TypeError("names are bytes")
    flags = AT_SYMLINK_NOFOLLOW | AT_NO_AUTOMOUNT | AT_STATX_SYNC_AS_STAT
    if name == b"":
        flags |= AT_EMPTY_PATH
    buf = _Statx()
    mask = STATX_BASIC_STATS | STATX_BTIME | STATX_MNT_ID
    if _statx(dirfd, name, flags, mask, ctypes.byref(buf)) != 0:
        _raise_errno("statx", name)
    got = buf.stx_mask
    return Stat(
        mode=buf.stx_mode,
        ino=buf.stx_ino,
        dev=os.makedev(buf.stx_dev_major, buf.stx_dev_minor),
        nlink=buf.stx_nlink,
        uid=buf.stx_uid,
        gid=buf.stx_gid,
        size=buf.stx_size,
        mtime_ns=_ts(buf.stx_mtime),
        atime_ns=_ts(buf.stx_atime),
        ctime_ns=_ts(buf.stx_ctime),
        btime_ns=_ts(buf.stx_btime) if got & STATX_BTIME else None,
        mnt_id=buf.stx_mnt_id if got & STATX_MNT_ID else None,
        attributes=buf.stx_attributes,
        attributes_mask=buf.stx_attributes_mask,
    )


def statx_or_none(dirfd: int, name: bytes) -> Stat | None:
    """Like statx, but ENOENT gives None."""
    try:
        return statx(dirfd, name)
    except FileNotFoundError:
        return None


# --- the single mutation primitive --------------------------------------------------------


def _check_component(name: bytes) -> None:
    if not isinstance(name, bytes):
        raise TypeError("names are bytes")
    if name in (b"", b".", b"..") or b"/" in name or b"\0" in name:
        raise ValueError(f"not a single path component: {name!r}")


def rename_noreplace(dirfd: int, old: bytes, new: bytes) -> None:
    """Rename ``old`` to ``new`` inside one directory; fail with EEXIST if ``new`` exists.

    Both names must be single components. Raises OSError with the kernel's errno.
    """
    _check_component(old)
    _check_component(new)
    if _renameat2(dirfd, old, dirfd, new, RENAME_NOREPLACE) != 0:
        e = ctypes.get_errno()
        raise OSError(e, f"rename: {os.strerror(e)}", os.fsdecode(old), None, os.fsdecode(new))


# --- directories ---------------------------------------------------------------------------


def open_dir(path: bytes, dirfd: int = AT_FDCWD) -> int:
    """Open a directory for listing, fsync and ioctl. Refuses a symlink as the last component."""
    if not isinstance(path, bytes):
        raise TypeError("paths are bytes")
    return os.open(path, DIR_OPEN_FLAGS, dir_fd=None if dirfd == AT_FDCWD else dirfd)


def list_dir(dirfd: int) -> list[tuple[bytes, str]]:
    """Names and d_type-derived kinds of every entry, without stat'ing any of them.

    Returns (name, kind) with kind one of 'file', 'dir', 'symlink', 'other', 'unknown'.
    """
    out: list[tuple[bytes, str]] = []
    # os.scandir(fd) duplicates the fd internally and yields str names decoded with
    # surrogateescape; os.fsencode restores the exact bytes. Rewind first: the duplicate
    # shares the file offset with dirfd.
    os.lseek(dirfd, 0, os.SEEK_SET)
    with os.scandir(dirfd) as it:
        for e in it:
            name = os.fsencode(e.name)
            try:
                if e.is_symlink():
                    kind = "symlink"
                elif e.is_dir(follow_symlinks=False):
                    kind = "dir"
                elif e.is_file(follow_symlinks=False):
                    kind = "file"
                else:
                    kind = "other"
            except OSError:
                kind = "unknown"
            out.append((name, kind))
    return out


def fsync_dir(dirfd: int) -> None:
    os.fsync(dirfd)


def readlinkat(dirfd: int, name: bytes) -> bytes:
    return os.readlink(name, dir_fd=dirfd)


def get_inode_flags(fd: int) -> int:
    """FS_IOC_GETFLAGS on an open (non-O_PATH) descriptor."""
    val = ctypes.c_long(0)
    if _ioctl(fd, FS_IOC_GETFLAGS, ctypes.byref(val)) != 0:
        _raise_errno("FS_IOC_GETFLAGS")
    return val.value & 0xFFFFFFFF


def dir_is_casefolded(dirfd: int) -> bool | None:
    """True/False from FS_IOC_GETFLAGS, None if the filesystem does not support the ioctl."""
    try:
        return bool(get_inode_flags(dirfd) & FS_CASEFOLD_FL)
    except OSError as e:
        if e.errno in (_errno.ENOTTY, _errno.EOPNOTSUPP, _errno.EINVAL, _errno.ENOSYS):
            return None
        raise


# --- the app's own files (journal) ---------------------------------------------------------


def fallocate_keep_size(fd: int, length: int) -> bool:
    """Reserve space without changing the file size. False if the filesystem cannot do it."""
    if _fallocate(fd, FALLOC_FL_KEEP_SIZE, 0, length) != 0:
        e = ctypes.get_errno()
        if e in (_errno.EOPNOTSUPP, _errno.ENOSYS):
            return False
        raise OSError(e, f"fallocate: {os.strerror(e)}")
    return True


def statvfs_fsid(fd: int) -> int:
    """f_fsid of the filesystem holding fd (Python exposes it as os.statvfs().f_fsid)."""
    return os.fstatvfs(fd).f_fsid



class RealOps:
    """The real filesystem behind the interface the executor, paths and recovery use.

    FakeFS (engine/fakefs.py) implements the same methods for tests.
    """

    AT_FDCWD = AT_FDCWD
    open_dir = staticmethod(open_dir)
    statx = staticmethod(statx)
    statx_or_none = staticmethod(statx_or_none)
    list_dir = staticmethod(list_dir)
    rename_noreplace = staticmethod(rename_noreplace)
    fsync_dir = staticmethod(fsync_dir)
    readlinkat = staticmethod(readlinkat)
    close = staticmethod(os.close)


REAL = RealOps()

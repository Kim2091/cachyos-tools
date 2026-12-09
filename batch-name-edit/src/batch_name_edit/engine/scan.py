"""Listing, recursion and filters (PLAN §3.2, §5.12).

Read-only. Directories are opened with sysops.DIR_OPEN_FLAGS (O_NOFOLLOW, never O_PATH);
entries are inspected with statx (no symlink following, no automount); no file content is read.
Unlisted entries of a directory are known by name and d_type only.
"""

from __future__ import annotations

import fnmatch
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable, Sequence

from . import sysops
from .fsinfo import FsInfo, default_case_rule, detect_case_rule, key_rule_for
from .model import DirRef, FileEntry, Kind, Snapshot, Volume
from .text import natural_key


class ScanError(Exception):
    """A path given by the user cannot be scanned at all (usage error)."""


class ScanCancelled(Exception):
    pass


@dataclass
class ScanOptions:
    recursive: bool = False
    max_depth: int = 32
    include_files: bool = True
    include_dirs: bool = True
    include_hidden: bool = False
    masks: tuple[str, ...] = ()          # glob patterns on the name; empty = everything
    mask_case_sensitive: bool = False
    max_items: int = 250_000
    cancel: Callable[[], bool] | None = None
    progress: Callable[[int], None] | None = None


def _kind(st: sysops.Stat) -> Kind:
    if st.is_symlink:
        return Kind.SYMLINK
    if st.is_dir:
        return Kind.DIR
    if st.is_reg:
        return Kind.FILE
    return Kind.OTHER


def strip_trailing_slashes(p: bytes) -> bytes:
    while len(p) > 1 and p.endswith(b"/"):
        p = p[:-1]
    return p


def split_item_path(arg: bytes, cwd: bytes | None = None) -> tuple[bytes, bytes]:
    """(canonical parent directory, last component). The last component is NEVER resolved.

    ``--items link`` therefore refers to the link itself (review finding: --items symlink trap).
    """
    if not isinstance(arg, bytes):
        raise TypeError("paths are bytes")
    p = strip_trailing_slashes(arg)
    if p in (b"", b"/"):
        raise ScanError("the root folder cannot be renamed")
    parent, base = os.path.split(p)
    if base in (b".", b".."):
        raise ScanError(f"{os.fsdecode(arg)!r}: '.' and '..' cannot be renamed; give the folder's name")
    if not parent:
        parent = cwd if cwd is not None else os.getcwdb()
    elif not os.path.isabs(parent):
        parent = os.path.join(cwd if cwd is not None else os.getcwdb(), parent)
    return os.path.realpath(parent), base


@dataclass
class _Builder:
    fsinfo: FsInfo
    opts: ScanOptions
    dirs: list[DirRef] = field(default_factory=list)
    entries: list[FileEntry] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    _dir_by_id: dict[tuple[int, int], int] = field(default_factory=dict)
    _seen_entries: set[tuple[int, int, bytes]] = field(default_factory=set)
    _volumes: dict[int, Volume] = field(default_factory=dict)

    def check_cancel(self) -> None:
        if self.opts.cancel and self.opts.cancel():
            raise ScanCancelled()

    def add_dir(self, fd: int, path: bytes) -> DirRef:
        st = sysops.statx(fd, b"")
        key = (st.dev, st.ino)
        if key in self._dir_by_id:
            return self.dirs[self._dir_by_id[key]]
        vol = self.fsinfo.volume_for_fd(fd)
        self._volumes[vol.mnt_id] = vol
        listing = dict(sysops.list_dir(fd))
        case_rule = detect_case_rule(fd, listing, default_case_rule(vol.fstype))
        try:
            name_max = os.fpathconf(fd, "PC_NAME_MAX")
        except OSError:
            name_max = 255
        d = DirRef(
            id=len(self.dirs),
            path=path,
            volume=vol,
            dev=st.dev,
            ino=st.ino,
            case_rule=case_rule,
            key_rule=key_rule_for(case_rule, vol.name_rules),
            name_rules=vol.name_rules,
            name_max=name_max,
            listing=listing,
            writable=os.access(path, os.W_OK | os.X_OK) and not vol.read_only,
            immutable=st.immutable,
            append_only=st.append_only,
            mode=st.mode,
            uid=st.uid,
        )
        self.dirs.append(d)
        self._dir_by_id[key] = d.id
        return d

    def add_entry(self, fd: int, d: DirRef, name: bytes, st: sysops.Stat, depth: int, rel_dir: bytes) -> FileEntry | None:
        k = (d.dev, d.ino, name)
        if k in self._seen_entries:
            return None
        if len(self.entries) >= self.opts.max_items:
            raise _Limit()
        self._seen_entries.add(k)
        kind = _kind(st)
        target = None
        if kind is Kind.SYMLINK:
            try:
                target = sysops.readlinkat(fd, name)
            except OSError:
                target = None
        dir_mnt = d.volume.mnt_id
        is_mp = bool(st.is_mount_root) or (st.mnt_id is not None and st.mnt_id != dir_mnt)
        has_below = False
        if kind is Kind.DIR and not is_mp:
            has_below = bool(self.fsinfo.mounts_below(os.path.join(d.path, name)))
        e = FileEntry(
            id=len(self.entries),
            dir_id=d.id,
            name=name,
            text=os.fsdecode(name),
            kind=kind,
            dev=st.dev,
            ino=st.ino,
            size=st.size,
            mtime_ns=st.mtime_ns,
            atime_ns=st.atime_ns,
            btime_ns=st.btime_ns,
            nlink=st.nlink,
            mode=st.mode,
            uid=st.uid,
            link_target=target,
            depth=depth,
            rel_dir=rel_dir,
            is_mountpoint=is_mp,
            has_mount_below=has_below,
            immutable=st.immutable,
            append_only=st.append_only,
        )
        self.entries.append(e)
        if self.opts.progress and len(self.entries) % 1000 == 0:
            self.opts.progress(len(self.entries))
        return e

    def snapshot(self) -> Snapshot:
        return Snapshot(
            snapshot_id=uuid.uuid4().hex,
            taken_at_ns=time.time_ns(),
            volumes=tuple(self._volumes.values()),
            dirs=tuple(self.dirs),
            entries=tuple(self.entries),
            notices=tuple(self.notices),
        )


class _Limit(Exception):
    pass


def describe_dir(path: bytes, fsinfo: FsInfo | None = None) -> DirRef:
    """The DirRef (volume, case rule, name rules) for one directory, as a scan would see it.

    ``path`` is canonicalised; it must name a directory (a symlink to one is refused).
    """
    real = os.path.realpath(strip_trailing_slashes(path))
    try:
        fd = sysops.open_dir(real)
    except OSError as e:
        raise ScanError(f"{os.fsdecode(path)}: cannot open as a folder: {e.strerror}") from e
    try:
        return _Builder(fsinfo or FsInfo(), ScanOptions()).add_dir(fd, real)
    finally:
        os.close(fd)


def scan_items(paths: Sequence[bytes], cwd: bytes | None = None, fsinfo: FsInfo | None = None) -> Snapshot:
    """Exactly the given items (CLI ITEMS, file-manager selection). Order is kept; duplicates dropped."""
    b = _Builder(fsinfo or FsInfo(), ScanOptions())
    by_parent: dict[bytes, tuple[int, DirRef]] = {}
    fd_of_dir: dict[int, int] = {}      # DirRef id -> the fd it was first opened with
    try:
        for arg in paths:
            parent, base = split_item_path(arg, cwd)
            if parent not in by_parent:
                try:
                    fd = sysops.open_dir(parent)
                except OSError as e:
                    raise ScanError(f"{os.fsdecode(arg)}: cannot open its folder: {e.strerror}") from e
                try:
                    d = b.add_dir(fd, parent)
                except BaseException:
                    os.close(fd)
                    raise
                if d.id in fd_of_dir:
                    # the same folder under another path (bind mount, symlinked path): look at its
                    # entries through the first fd, so mount ids compare against the right mount
                    os.close(fd)
                    fd = fd_of_dir[d.id]
                else:
                    fd_of_dir[d.id] = fd
                by_parent[parent] = (fd, d)
            fd, d = by_parent[parent]
            try:
                st = sysops.statx(fd, base)
            except FileNotFoundError as e:
                raise ScanError(f"{os.fsdecode(arg)}: does not exist") from e
            if base not in d.listing:
                # a case-insensitive folder found it under another spelling: never plan with a
                # name that is not the one on disk
                want = os.fsdecode(base).casefold()
                on_disk = [n for n in d.listing if os.fsdecode(n).casefold() == want]
                hint = f"; on disk it is spelled {os.fsdecode(on_disk[0])!r}" if on_disk else ""
                raise ScanError(f"{os.fsdecode(arg)}: not found with that exact spelling{hint}")
            b.add_entry(fd, d, base, st, 0, b"")
    except _Limit:
        b.notices.append(f"item limit reached ({b.opts.max_items}); the rest was not listed")
    finally:
        for fd in fd_of_dir.values():
            os.close(fd)
    return b.snapshot()


def _matches(name: str, opts: ScanOptions) -> bool:
    if not opts.masks:
        return True
    if opts.mask_case_sensitive:
        return any(fnmatch.fnmatchcase(name, m) for m in opts.masks)
    low = name.casefold()
    return any(fnmatch.fnmatchcase(low, m.casefold()) for m in opts.masks)


def scan_folder(root: bytes, opts: ScanOptions | None = None, fsinfo: FsInfo | None = None) -> Snapshot:
    """Entries inside ``root`` (and below it when recursive). ``root`` itself is not an entry."""
    opts = opts or ScanOptions()
    root = os.path.realpath(strip_trailing_slashes(root))
    b = _Builder(fsinfo or FsInfo(), opts)
    try:
        fd = sysops.open_dir(root)
    except OSError as e:
        raise ScanError(f"{os.fsdecode(root)}: cannot open: {e.strerror}") from e
    visited: set[tuple[int, int]] = set()
    try:
        _walk(b, fd, root, 0, b"", visited)
    except _Limit:
        b.notices.append(f"item limit reached ({opts.max_items}); the rest was not listed")
    finally:
        os.close(fd)
    return b.snapshot()


def _walk(b: _Builder, fd: int, path: bytes, depth: int, rel: bytes, visited: set) -> None:
    b.check_cancel()
    d = b.add_dir(fd, path)
    if (d.dev, d.ino) in visited:
        return
    visited.add((d.dev, d.ino))
    opts = b.opts
    names = sorted(d.listing, key=lambda n: natural_key(os.fsdecode(n)))
    subdirs: list[tuple[bytes, sysops.Stat]] = []
    for name in names:
        if not opts.include_hidden and name.startswith(b"."):
            continue
        try:
            st = sysops.statx(fd, name)
        except FileNotFoundError:
            continue  # vanished since listing
        kind = _kind(st)
        wanted = (kind is Kind.DIR and opts.include_dirs) or (kind is not Kind.DIR and opts.include_files)
        if wanted and _matches(os.fsdecode(name), opts):
            b.add_entry(fd, d, name, st, depth, rel)
        if kind is Kind.DIR and opts.recursive:
            subdirs.append((name, st))
    if not opts.recursive or depth + 1 > opts.max_depth:
        if opts.recursive and subdirs:
            b.notices.append(f"depth limit {opts.max_depth} reached below {os.fsdecode(path)}")
        return
    for name, st in subdirs:
        is_mp = bool(st.is_mount_root) or (st.mnt_id is not None and st.mnt_id != d.volume.mnt_id)
        if is_mp:
            b.notices.append(f"not entering mount point {os.fsdecode(os.path.join(path, name))}")
            continue
        if (st.dev, st.ino) in visited:
            continue
        try:
            sub = sysops.open_dir(name, dirfd=fd)
        except OSError as e:
            b.notices.append(f"cannot open {os.fsdecode(os.path.join(path, name))}: {e.strerror}")
            continue
        try:
            now = sysops.statx(sub, b"")
            if (now.dev, now.ino) != (st.dev, st.ino):
                b.notices.append(f"{os.fsdecode(os.path.join(path, name))} changed while scanning; skipped")
                continue
            _walk(b, sub, os.path.join(path, name), depth + 1, os.path.join(rel, name) if rel else name, visited)
        finally:
            os.close(sub)

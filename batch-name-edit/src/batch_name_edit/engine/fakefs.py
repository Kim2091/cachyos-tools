"""In-memory filesystem implementing the sysops interface (PLAN §6.2, Tier A).

Knobs: case folding (any key function), name alteration (vfat-like trailing-dot drop), WEAK
inode numbers (renumbered on remount), power-cut mode (renames not followed by a directory
fsync are lost by crash()), errno injection and a hook before each rename (adversary).
Nothing here touches the real disk.
"""

from __future__ import annotations

import errno as E
import os
import random
from dataclasses import dataclass, field
from typing import Callable

from .sysops import AT_FDCWD, Stat

S_DIR, S_REG, S_LNK, S_FIFO = 0o040000, 0o100000, 0o120000, 0o010000


@dataclass
class Node:
    ino: int
    fmt: int
    perm: int
    size: int = 0
    mtime_ns: int = 0
    content: bytes = b""
    target: bytes | None = None
    nlink: int = 1
    children: dict[bytes, int] = field(default_factory=dict)     # dirs only: name -> inode
    durable: dict[bytes, int] = field(default_factory=dict)      # as of the last fsync (power-cut mode)


def _oserr(code: int, name: bytes | None = None) -> OSError:
    return OSError(code, os.strerror(code), None if name is None else os.fsdecode(name))


class FakeFS:
    AT_FDCWD = AT_FDCWD

    def __init__(self, *, fold: Callable[[bytes], object] | None = None, strip_trailing_dot: bool = False,
                 weak: bool = False, name_max: int = 255, dev: int = os.makedev(0, 99), seed: int = 0):
        self.fold = fold
        self.strip_trailing_dot = strip_trailing_dot
        self.weak = weak
        self.name_max = name_max
        self.dev = dev
        self.rng = random.Random(seed)
        self.nodes: dict[int, Node] = {}
        self._next_ino = 2
        self.nodes[1] = Node(1, S_DIR, 0o755)
        self.fds: dict[int, int] = {}
        self._next_fd = 1000
        self.inject: Callable[[str, tuple], int | None] | None = None   # (op, args) -> errno or None
        self.before_rename: Callable[["FakeFS", int, bytes, bytes], None] | None = None
        self.log: list[tuple] = []

    # --- setup helpers (tests) ---------------------------------------------------------------

    def _new(self, fmt, perm, **kw) -> Node:
        n = Node(self._next_ino, fmt, perm, **kw)
        self.nodes[n.ino] = n
        self._next_ino += 1
        return n

    def _parent_and_name(self, path: bytes) -> tuple[Node, bytes]:
        parent, name = os.path.split(path.rstrip(b"/"))
        return self._walk(parent or b"/"), name

    def make_dir(self, path: bytes) -> int:
        p, name = self._parent_and_name(path)
        n = self._new(S_DIR, 0o755)
        self._link(p, name, n.ino)
        return n.ino

    def make_dirs(self, path: bytes) -> None:
        cur = b""
        for part in [x for x in path.split(b"/") if x]:
            cur += b"/" + part
            if self._lookup(self._walk(os.path.dirname(cur) or b"/"), part) is None:
                self.make_dir(cur)

    def make_file(self, path: bytes, content: bytes = b"", mtime_ns: int = 1_700_000_000 * 10**9) -> int:
        p, name = self._parent_and_name(path)
        n = self._new(S_REG, 0o644, size=len(content), content=content, mtime_ns=mtime_ns)
        self._link(p, name, n.ino)
        return n.ino

    def symlink(self, path: bytes, target: bytes) -> int:
        p, name = self._parent_and_name(path)
        n = self._new(S_LNK, 0o777, target=target, size=len(target))
        self._link(p, name, n.ino)
        return n.ino

    def hardlink(self, existing: bytes, path: bytes) -> None:
        src_p, src_name = self._parent_and_name(existing)
        ino = self._lookup(src_p, src_name)
        p, name = self._parent_and_name(path)
        self._link(p, name, ino)
        self.nodes[ino].nlink += 1

    def make_fifo(self, path: bytes) -> int:
        p, name = self._parent_and_name(path)
        n = self._new(S_FIFO, 0o644)
        self._link(p, name, n.ino)
        return n.ino

    def sync_all(self) -> None:
        for n in self.nodes.values():
            if n.fmt == S_DIR:
                n.durable = dict(n.children)

    def _link(self, parent: Node, name: bytes, ino: int) -> None:
        if self._lookup(parent, name) is not None:
            raise _oserr(E.EEXIST, name)
        parent.children[self._stored(name)] = ino

    # --- name rules ---------------------------------------------------------------------------

    def _stored(self, name: bytes) -> bytes:
        if self.strip_trailing_dot:
            s = name.rstrip(b".")
            return s or name
        return name

    def _lookup_name(self, parent: Node, name: bytes) -> bytes | None:
        name = self._stored(name)
        if name in parent.children:
            return name
        if self.fold is not None:
            k = self.fold(name)
            for n in parent.children:
                if self.fold(n) == k:
                    return n
        return None

    def _lookup(self, parent: Node, name: bytes) -> int | None:
        n = self._lookup_name(parent, name)
        return None if n is None else parent.children[n]

    def _walk(self, path: bytes, follow_last: bool = True, depth: int = 0) -> Node:
        if depth > 40:
            raise _oserr(E.ELOOP)
        if not path.startswith(b"/"):
            raise _oserr(E.EINVAL)
        node = self.nodes[1]
        parts = [p for p in path.split(b"/") if p and p != b"."]
        cur_path = b""
        for i, part in enumerate(parts):
            if node.fmt != S_DIR:
                raise _oserr(E.ENOTDIR)
            if part == b"..":
                cur_path = os.path.dirname(cur_path) or b""
                node = self._walk(cur_path or b"/", depth=depth + 1)
                continue
            ino = self._lookup(node, part)
            if ino is None:
                raise _oserr(E.ENOENT, part)
            child = self.nodes[ino]
            last = i == len(parts) - 1
            if child.fmt == S_LNK and (follow_last or not last):
                t = child.target
                base = t if t.startswith(b"/") else (cur_path or b"") + b"/" + t
                rest = b"/".join(parts[i + 1:])
                return self._walk(os.path.normpath(base + (b"/" + rest if rest else b"")), follow_last, depth + 1)
            node = child
            cur_path += b"/" + part
        return node

    def _check(self, op: str, *args) -> None:
        self.log.append((op,) + args)
        if self.inject is not None:
            code = self.inject(op, args)
            if code:
                raise _oserr(code)

    # --- the sysops interface -----------------------------------------------------------------

    def open_dir(self, path: bytes, dirfd: int = AT_FDCWD) -> int:
        self._check("open_dir", path)
        if dirfd != AT_FDCWD:
            raise NotImplementedError("FakeFS opens absolute paths only")
        node = self._walk(path, follow_last=False)
        if node.fmt == S_LNK:
            raise _oserr(E.ELOOP, path)
        if node.fmt != S_DIR:
            raise _oserr(E.ENOTDIR, path)
        fd = self._next_fd
        self._next_fd += 1
        self.fds[fd] = node.ino
        return fd

    def close(self, fd: int) -> None:
        if fd not in self.fds:
            raise _oserr(E.EBADF)
        del self.fds[fd]

    def _dir(self, fd: int) -> Node:
        if fd not in self.fds:
            raise _oserr(E.EBADF)
        ino = self.fds[fd]
        if ino not in self.nodes:
            raise _oserr(E.ENOENT)
        return self.nodes[ino]

    def _stat(self, n: Node) -> Stat:
        return Stat(mode=n.fmt | n.perm, ino=n.ino, dev=self.dev, nlink=n.nlink if n.fmt != S_DIR else 2,
                    uid=os.getuid(), gid=os.getgid(), size=n.size, mtime_ns=n.mtime_ns, atime_ns=n.mtime_ns,
                    ctime_ns=n.mtime_ns, btime_ns=None, mnt_id=1, attributes=0, attributes_mask=0)

    def statx(self, dirfd: int, name: bytes) -> Stat:
        self._check("statx", dirfd, name)
        d = self._dir(dirfd)
        if name == b"":
            return self._stat(d)
        ino = self._lookup(d, name)
        if ino is None:
            raise _oserr(E.ENOENT, name)
        return self._stat(self.nodes[ino])

    def statx_or_none(self, dirfd: int, name: bytes) -> Stat | None:
        try:
            return self.statx(dirfd, name)
        except FileNotFoundError:
            return None

    def list_dir(self, dirfd: int) -> list[tuple[bytes, str]]:
        self._check("list_dir", dirfd)
        d = self._dir(dirfd)
        kinds = {S_DIR: "dir", S_REG: "file", S_LNK: "symlink"}
        return [(n, kinds.get(self.nodes[i].fmt, "other")) for n, i in d.children.items()]

    def readlinkat(self, dirfd: int, name: bytes) -> bytes:
        d = self._dir(dirfd)
        ino = self._lookup(d, name)
        if ino is None:
            raise _oserr(E.ENOENT, name)
        n = self.nodes[ino]
        if n.fmt != S_LNK:
            raise _oserr(E.EINVAL, name)
        return n.target

    def rename_noreplace(self, dirfd: int, old: bytes, new: bytes) -> None:
        for c in (old, new):
            if not c or b"/" in c or b"\0" in c or c in (b".", b".."):
                raise ValueError("not a single name component")
        if self.before_rename is not None:
            self.before_rename(self, dirfd, old, new)
        self._check("rename", dirfd, old, new)
        d = self._dir(dirfd)
        src = self._lookup_name(d, old)
        if src is None:
            raise _oserr(E.ENOENT, old)
        if len(new) > self.name_max:
            raise _oserr(E.ENAMETOOLONG, new)
        if self._lookup_name(d, new) is not None:
            raise _oserr(E.EEXIST, new)
        ino = d.children.pop(src)
        d.children[self._stored(new)] = ino

    def fsync_dir(self, dirfd: int) -> None:
        self._check("fsync_dir", dirfd)
        d = self._dir(dirfd)
        d.durable = dict(d.children)

    # --- test controls ------------------------------------------------------------------------

    def crash(self) -> None:
        """Power cut: every directory falls back to its last fsynced contents; fds are gone."""
        for n in self.nodes.values():
            if n.fmt == S_DIR:
                n.children = dict(n.durable)
        self.fds.clear()

    def remount(self) -> None:
        """New device number; on a WEAK filesystem every inode number changes too."""
        self.dev = os.makedev(0, os.major(self.dev) * 0 + os.minor(self.dev) + 1)
        self.fds.clear()
        if self.weak:
            old = list(self.nodes)
            new = old[:]
            self.rng.shuffle(new)
            base = max(old) + 1000
            remap = {o: base + i for i, o in enumerate(new)}
            remap[1] = 1
            nodes = {}
            for o, n in self.nodes.items():
                n.ino = remap[o]
                n.children = {k: remap[v] for k, v in n.children.items()}
                n.durable = {k: remap[v] for k, v in n.durable.items()}
                nodes[n.ino] = n
            self.nodes = nodes

    def tree(self, path: bytes = b"/") -> dict[bytes, tuple[str, int, bytes]]:
        """path -> (kind, inode, content or link target), for whole-tree comparisons."""
        out = {}

        def rec(node: Node, p: bytes):
            for name, ino in node.children.items():
                c = self.nodes[ino]
                cp = (p.rstrip(b"/") + b"/" + name)
                kind = {S_DIR: "dir", S_REG: "file", S_LNK: "symlink"}.get(c.fmt, "other")
                out[cp] = (kind, ino, c.content if c.fmt == S_REG else (c.target or b""))
                if c.fmt == S_DIR:
                    rec(c, cp)
        rec(self._walk(path), path)
        return out


def lower_fold(name: bytes) -> str:
    """A narrow fold (ASCII-ish lower), narrower than the engine's broad key."""
    return os.fsdecode(name).lower()


def snapshot_of(fs: FakeFS, root: bytes, recursive: bool = True, fstype: str | None = None):
    """A Snapshot of a FakeFS tree, as scan.scan_folder would build it (hidden entries included)."""
    import uuid as _uuid

    from .model import (CaseRule, DirRef, FileEntry, IdentityStrength, Kind, NameRules, Snapshot,
                        Volume)
    from .text import natural_key

    rule = CaseRule.INSENSITIVE if fs.fold is not None else CaseRule.SENSITIVE
    rules = NameRules.WINDOWS if fs.strip_trailing_dot else NameRules.POSIX
    vol = Volume(1, fstype or ("vfat" if fs.strip_trailing_dot else "tmpfs"), b"/", "fake", "FAKE-UUID", 1, True,
                 None, IdentityStrength.WEAK if fs.weak else IdentityStrength.STRONG, rules,
                 not fs.strip_trailing_dot, False)
    dirs, entries = [], []
    kinds = {S_DIR: Kind.DIR, S_REG: Kind.FILE, S_LNK: Kind.SYMLINK}

    def walk(path: bytes, depth: int, rel: bytes):
        fd = fs.open_dir(path)
        try:
            st = fs.statx(fd, b"")
            listing = dict(fs.list_dir(fd))
            key_rule = CaseRule.INSENSITIVE if rules is NameRules.WINDOWS else rule
            d = DirRef(len(dirs), path, vol, st.dev, st.ino, rule, key_rule, rules, fs.name_max, listing,
                       True, False, False, st.mode, st.uid)
            dirs.append(d)
            subdirs = []
            for name in sorted(listing, key=lambda n: natural_key(os.fsdecode(n))):
                s = fs.statx(fd, name)
                kind = kinds.get(s.mode & 0o170000, Kind.OTHER)
                target = fs.readlinkat(fd, name) if kind is Kind.SYMLINK else None
                entries.append(FileEntry(len(entries), d.id, name, os.fsdecode(name), kind, s.dev, s.ino, s.size,
                                         s.mtime_ns, s.atime_ns, None, s.nlink, s.mode, s.uid, target, depth, rel,
                                         False, False, False))
                if kind is Kind.DIR:
                    subdirs.append(name)
        finally:
            fs.close(fd)
        if recursive:
            for name in subdirs:
                walk(os.path.join(path, name), depth + 1, os.path.join(rel, name) if rel else name)

    walk(root.rstrip(b"/") or b"/", 0, b"")
    return Snapshot(_uuid.uuid4().hex, 0, (vol,), tuple(dirs), tuple(entries))

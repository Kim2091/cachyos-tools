"""Mounts, volumes, allowlist lookup, case rule, name rules (PLAN §3.2, §5.2, §5.5).

Nothing here changes anything on disk. Lookups of other names go through ``fstatat`` with
AT_SYMLINK_NOFOLLOW | AT_NO_AUTOMOUNT (sysops.statx); no user file is opened.
"""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass

from . import sysops
from .fs_allowlist import ALLOWLIST, refusal_reason
from .model import CaseRule, IdentityStrength, NameRules, Volume

_OCTAL = re.compile(rb"\\([0-7]{3})")


def _unescape(field: bytes) -> bytes:
    """mountinfo escapes space, tab, newline and backslash as \\ooo."""
    return _OCTAL.sub(lambda m: bytes([int(m.group(1), 8)]), field)


@dataclass(frozen=True)
class MountEntry:
    mount_id: int
    parent_id: int
    majmin: str
    root: bytes
    mountpoint: bytes
    options: tuple[str, ...]
    fstype: str
    source: str
    super_options: tuple[str, ...]

    @property
    def read_only(self) -> bool:
        return "ro" in self.options or "ro" in self.super_options


def read_mountinfo(path: str = "/proc/self/mountinfo") -> dict[int, MountEntry]:
    out: dict[int, MountEntry] = {}
    with open(path, "rb") as f:
        for line in f:
            parts = line.rstrip(b"\n").split(b" ")
            sep = parts.index(b"-")
            e = MountEntry(
                mount_id=int(parts[0]),
                parent_id=int(parts[1]),
                majmin=parts[2].decode(),
                root=_unescape(parts[3]),
                mountpoint=_unescape(parts[4]),
                options=tuple(parts[5].decode("utf-8", "replace").split(",")),
                fstype=parts[sep + 1].decode("utf-8", "replace"),
                source=_unescape(parts[sep + 2]).decode("utf-8", "replace"),
                super_options=tuple(parts[sep + 3].decode("utf-8", "replace").split(",")) if len(parts) > sep + 3 else (),
            )
            out[e.mount_id] = e
    return out


def _uuid_for_source(source: str) -> str | None:
    """Filesystem UUID / volume serial, without opening anything: match /dev/disk/by-uuid links."""
    if not source.startswith("/dev/"):
        return None
    try:
        real = os.path.realpath(source)
        for link in os.listdir("/dev/disk/by-uuid"):
            if os.path.realpath(os.path.join("/dev/disk/by-uuid", link)) == real:
                return link
    except OSError:
        return None
    return None


class FsInfo:
    """Caches the mount table and volumes for one scan. Create a new one per scan."""

    def __init__(self, mountinfo_path: str = "/proc/self/mountinfo"):
        self.mounts = read_mountinfo(mountinfo_path)
        self._volumes: dict[int, Volume] = {}

    def volume_for_fd(self, dirfd: int) -> Volume:
        st = sysops.statx(dirfd, b"")
        if st.mnt_id is None:
            raise OSError("kernel did not report a mount id (statx STATX_MNT_ID)")
        if st.mnt_id in self._volumes:
            return self._volumes[st.mnt_id]
        m = self.mounts.get(st.mnt_id)
        if m is None:  # mounted after we read the table
            self.mounts = read_mountinfo()
            m = self.mounts.get(st.mnt_id)
        if m is None:
            raise OSError(f"mount {st.mnt_id} not found in /proc/self/mountinfo")
        entry = ALLOWLIST.get(m.fstype)
        vol = Volume(
            mnt_id=m.mount_id,
            fstype=m.fstype,
            mountpoint=m.mountpoint,
            source=m.source,
            uuid=_uuid_for_source(m.source),
            fsid=sysops.statvfs_fsid(dirfd),
            allowlisted=entry is not None,
            refusal=None if entry else refusal_reason(m.fstype),
            identity=IdentityStrength(entry.identity) if entry else IdentityStrength.WEAK,
            name_rules=NameRules(entry.name_rules) if entry else NameRules.WINDOWS,
            journaled=entry.journaled if entry else False,
            read_only=m.read_only,
        )
        self._volumes[st.mnt_id] = vol
        return vol

    def mounts_below(self, path: bytes) -> list[MountEntry]:
        prefix = path.rstrip(b"/") + b"/"
        return [m for m in self.mounts.values() if m.mountpoint.startswith(prefix)]


# --- collision keys ------------------------------------------------------------------------


def broad_key(text: str) -> str:
    """Deliberately broader than any real filesystem folding (PLAN §5.2)."""
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", text).casefold())


def name_key(name: bytes, rule: CaseRule) -> bytes | str:
    if rule is CaseRule.SENSITIVE:
        return name
    return broad_key(os.fsdecode(name))


def _swap_case(text: str) -> str | None:
    """Case-swapped variant that differs from text, preferring ASCII letters; None if no cased letter."""
    swapped = text.swapcase()
    return swapped if swapped != text else None


def detect_case_rule(dirfd: int, listing: dict[bytes, str], default: CaseRule) -> CaseRule:
    """What the directory does, decided without changing anything (PLAN §5.2 steps 1-4)."""
    # 1. Two existing entries share a folded key -> the directory distinguishes them.
    seen: set[str] = set()
    for name in listing:
        k = broad_key(os.fsdecode(name))
        if k in seen:
            return CaseRule.SENSITIVE
        seen.add(k)
    # 2. Casefold flag on the directory.
    cf = sysops.dir_is_casefolded(dirfd)
    if cf:
        return CaseRule.INSENSITIVE
    # 3. Probe one entry whose case-swapped name is not itself listed (hard-link false positive).
    candidates = []
    for name in listing:
        text = os.fsdecode(name)
        sw = _swap_case(text)
        if sw is None:
            continue
        try:
            sw_b = os.fsencode(sw)
        except UnicodeEncodeError:
            continue
        if sw_b in listing:
            continue
        ascii_cased = any(c.isascii() and c.isalpha() for c in text)
        candidates.append((0 if ascii_cased else 1, name, sw_b))
    candidates.sort(key=lambda c: c[0])
    for _, name, sw_b in candidates[:3]:
        try:
            orig = sysops.statx(dirfd, name)
        except FileNotFoundError:
            continue  # vanished; try another
        other = sysops.statx_or_none(dirfd, sw_b)
        if other is None:
            return CaseRule.SENSITIVE
        if (other.dev, other.ino) == (orig.dev, orig.ino):
            return CaseRule.INSENSITIVE
        return CaseRule.SENSITIVE
    # 4. Nothing usable: per-filesystem default.
    return default


def key_rule_for(case_rule: CaseRule, name_rules: NameRules) -> CaseRule:
    """The rule used for collision keys. Never narrower than the directory's behaviour.

    WINDOWS-rules filesystems always use the broad key (docs/implementation-notes.md item 3).
    """
    if name_rules is NameRules.WINDOWS:
        return CaseRule.INSENSITIVE
    return case_rule


def default_case_rule(fstype: str) -> CaseRule:
    e = ALLOWLIST.get(fstype)
    return CaseRule(e.default_case_rule) if e else CaseRule.UNKNOWN

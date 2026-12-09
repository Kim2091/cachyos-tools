"""Core data model (PLAN §3.2). Plain frozen dataclasses; names and paths are bytes."""

from __future__ import annotations

import os
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Mapping
from enum import Enum


class CaseRule(str, Enum):
    SENSITIVE = "SENSITIVE"
    INSENSITIVE = "INSENSITIVE"
    UNKNOWN = "UNKNOWN"


class NameRules(str, Enum):
    POSIX = "POSIX"
    WINDOWS = "WINDOWS"


class IdentityStrength(str, Enum):
    STRONG = "STRONG"
    WEAK = "WEAK"


class Kind(str, Enum):
    FILE = "file"
    DIR = "dir"
    SYMLINK = "symlink"
    OTHER = "other"


def decode_name(name: bytes) -> str:
    """Bytes -> str that round-trips exactly (surrogateescape)."""
    return os.fsdecode(name)


def encode_name(text: str) -> bytes:
    """str -> bytes; raises UnicodeEncodeError for lone surrogates that are not escapes."""
    return os.fsencode(text)


@dataclass(frozen=True)
class Volume:
    """One mounted filesystem as the engine sees it."""

    mnt_id: int
    fstype: str
    mountpoint: bytes
    source: str
    uuid: str | None
    fsid: int
    allowlisted: bool
    refusal: str | None          # why it is refused, if not allowlisted
    identity: IdentityStrength
    name_rules: NameRules
    journaled: bool
    read_only: bool


@dataclass(frozen=True, eq=False)
class DirRef:
    """A directory that contains listed items."""

    id: int
    path: bytes                    # canonical
    volume: Volume
    dev: int
    ino: int
    case_rule: CaseRule            # what the directory itself does (measured per directory)
    key_rule: CaseRule             # the rule used for collision keys (may be broader, never narrower)
    name_rules: NameRules
    name_max: int
    listing: dict[bytes, str]      # every entry name -> kind from d_type; nothing lstat'ed
    writable: bool
    immutable: bool
    append_only: bool
    mode: int = 0o40755            # for the sticky-bit ownership rule
    uid: int = -1


@dataclass(frozen=True)
class FileEntry:
    id: int
    dir_id: int
    name: bytes
    text: str
    kind: Kind
    dev: int
    ino: int
    size: int
    mtime_ns: int
    atime_ns: int
    btime_ns: int | None
    nlink: int
    mode: int
    uid: int
    link_target: bytes | None
    depth: int
    rel_dir: bytes                 # directory relative to the scan root (b"" for top level)
    is_mountpoint: bool
    has_mount_below: bool
    immutable: bool
    append_only: bool = False


@dataclass(frozen=True, eq=False)
class Snapshot:
    snapshot_id: str
    taken_at_ns: int
    volumes: tuple[Volume, ...]
    dirs: tuple[DirRef, ...]
    entries: tuple[FileEntry, ...]
    notices: tuple[str, ...] = field(default=())   # scan notices (limits hit, skipped items)

    def dir(self, dir_id: int) -> DirRef:
        return self.dirs[dir_id]

    def entry(self, entry_id: int) -> FileEntry:
        return self.entries[entry_id]

    def path_of(self, entry: FileEntry) -> bytes:
        return os.path.join(self.dirs[entry.dir_id].path, entry.name)


Selection = tuple[int, ...]  # selected entry ids in visible order; a value, never a view state


# --- recipes and previews (PLAN §3.2, §4) ---------------------------------------------------


@dataclass(frozen=True)
class Step:
    kind: str
    enabled: bool = True
    params: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Recipe:
    """Pure data. ``options``: ``tar_extension`` (default True), ``folder_extension`` (default False)."""

    steps: tuple[Step, ...] = ()
    options: Mapping[str, Any] = field(default_factory=dict)
    schema: int = 1

    def option(self, key: str, default: Any) -> Any:
        return self.options.get(key, default)

    def canonical_json(self) -> str:
        return json.dumps({"schema": self.schema, "options": dict(self.options),
                           "steps": [{"kind": s.kind, "enabled": s.enabled, "params": dict(s.params)}
                                     for s in self.steps]},
                          sort_keys=True, ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True)
class FrozenContext:
    """Everything a preview may depend on besides snapshot, recipe and selection (PLAN §4.5)."""

    now_ns: int
    tz: str                                   # IANA zone name used for "local" times, or "UTC"
    clipboard: str | None = None
    rng_seed: bytes = b"\0" * 32
    pairs: Mapping[bytes, bytes] = field(default_factory=dict)   # absolute old path -> new name

    def canonical_json(self) -> str:
        return json.dumps({"now_ns": self.now_ns, "tz": self.tz, "clipboard": self.clipboard,
                           "rng_seed": self.rng_seed.hex(),
                           "pairs": sorted([k.hex(), v.hex()] for k, v in self.pairs.items())},
                          sort_keys=True, ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True)
class Diagnostic:
    severity: str              # "ERROR" | "ACK" | "INFO"
    code: str
    message: str
    related: tuple[int, ...] = ()


@dataclass(frozen=True)
class PreviewRow:
    entry_id: int
    new_text: str
    new_bytes: bytes
    changed: bool              # new_bytes != old bytes (never compared by key)
    diagnostics: tuple[Diagnostic, ...] = ()
    adjusted: bool = False     # changed by the duplicate-suffix step


@dataclass(frozen=True)
class Preview:
    preview_id: str
    snapshot_id: str
    selection: Selection
    rows: tuple[PreviewRow, ...]
    diagnostics: tuple[Diagnostic, ...] = ()
    uses_dir_count: bool = False
    validated: bool = False    # set only by validate.validate(); plans need it

    @property
    def has_errors(self) -> bool:
        return any(d.severity == "ERROR" for d in self.diagnostics) or any(
            d.severity == "ERROR" for r in self.rows for d in r.diagnostics)


def preview_id(snapshot_id: str, recipe: Recipe, ctx: FrozenContext, selection: Selection) -> str:
    h = hashlib.sha256()
    for part in (snapshot_id, recipe.canonical_json(), ctx.canonical_json(), ",".join(map(str, selection))):
        h.update(part.encode("utf-8", "surrogatepass"))
        h.update(b"\0")
    return h.hexdigest()

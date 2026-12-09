"""What the list shows: filters and sort order over one scan (PLAN §7.1, §7.2). No Qt.

The scan always includes files, folders and hidden entries; the Show filters below only hide
rows, so changing them never rescans. Subfolders and depth need a rescan (``needs_rescan``).
"""
from __future__ import annotations

import fnmatch
import os
import re
from dataclasses import dataclass, replace

from ..engine.model import FileEntry, Kind, Snapshot

FILE_KINDS = (Kind.FILE, Kind.SYMLINK, Kind.OTHER)

SORT_COLUMNS = ("name", "new", "status", "folder", "size", "modified")


@dataclass(frozen=True)
class Filter:
    mask: str = ""                 # glob patterns separated by ';' or spaces; empty = everything
    files: bool = True
    folders: bool = True
    hidden: bool = False
    subfolders: bool = False
    depth: int = 3                 # subfolder levels below the folder (with subfolders on)

    def masks(self) -> tuple[str, ...]:
        return tuple(m.casefold() for m in re.split(r"[;\s]+", self.mask.strip()) if m and m != "*")

    def needs_rescan(self, other: "Filter") -> bool:
        return (self.subfolders, self.depth if self.subfolders else 0) != \
               (other.subfolders, other.depth if other.subfolders else 0)

    def with_(self, **kw) -> "Filter":
        return replace(self, **kw)


def _hidden(e: FileEntry) -> bool:
    if e.name.startswith(b"."):
        return True
    return any(part.startswith(b".") for part in e.rel_dir.split(b"/") if part)


def visible_ids(snap: Snapshot | None, flt: Filter) -> list[int]:
    """Entry ids the filter lets through, in scan order."""
    if snap is None:
        return []
    masks = flt.masks()
    out = []
    for e in snap.entries:
        if e.kind is Kind.DIR:
            if not flt.folders:
                continue
        elif not flt.files:
            continue
        if not flt.hidden and _hidden(e):
            continue
        if masks:
            n = os.fsdecode(e.name).casefold()
            if not any(fnmatch.fnmatchcase(n, m) for m in masks):
                continue
        out.append(e.id)
    return out


def _num(m) -> str:
    d = m.group(1)
    n = d.lstrip("0") or "0"
    # a number sorts before text at the same place (\x01), then by length, then by digits
    return f"\x01{len(n):05d}{n}"


_DIGITS = re.compile(r"(\d+)")


def natural_key(text: str) -> str:
    """'file2' before 'file10'; case-insensitive, then exact text as the tie-break.

    One flat string, so a sort compares keys in C without calling back into Python (a 100k sort
    on the listing worker then holds the interpreter lock only briefly: M7 GUI budget)."""
    return _DIGITS.sub(_num, text.casefold()) + "\x00" + text


def sort_ids(snap: Snapshot, ids: list[int], column: str, descending: bool,
             new_text: dict[int, str] | None = None, status_rank: dict[int, int] | None = None) -> list[int]:
    """A stable sort; ties keep scan order, so equal keys never reshuffle between sorts."""
    E = snap.entries
    if column == "name":
        key = lambda i: natural_key(E[i].text)                                         # noqa: E731
    elif column == "new":
        nt = new_text or {}
        key = lambda i: (i not in nt, natural_key(nt.get(i, "")))                     # noqa: E731
    elif column == "status":
        sr = status_rank or {}
        key = lambda i: sr.get(i, 99)                                                  # noqa: E731
    elif column == "folder":
        key = lambda i: (natural_key(os.fsdecode(E[i].rel_dir)), natural_key(E[i].text))   # noqa: E731
    elif column == "size":
        key = lambda i: (E[i].kind is not Kind.DIR, E[i].size)                         # noqa: E731
    elif column == "modified":
        key = lambda i: E[i].mtime_ns                                                  # noqa: E731
    else:
        raise ValueError(f"unknown sort column {column!r}")
    return sorted(ids, key=key, reverse=descending)

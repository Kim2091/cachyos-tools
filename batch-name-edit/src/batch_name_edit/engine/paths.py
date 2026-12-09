"""Locate directories top-down after partial renames; rebase paths (PLAN §5.4, §5.10)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Callable, Iterable

from .sysops import Stat


@dataclass(frozen=True)
class DirItem:
    """A directory that is itself renamed by the batch.

    ``ref_path`` is its path in the reference layout (the layout the requested paths use);
    ``names`` are the names it may have now in its parent, in the order to try (e.g. old,
    temp, new); ``match`` decides whether a found entry is this directory.
    """

    ref_path: bytes
    names: tuple[bytes, ...]
    dev: int
    ino: int


def rebase(path: bytes, old_prefix: bytes, new_prefix: bytes) -> bytes:
    if path == old_prefix:
        return new_prefix
    if path.startswith(old_prefix.rstrip(b"/") + b"/"):
        return new_prefix.rstrip(b"/") + path[len(old_prefix.rstrip(b"/")):]
    return path


def default_match(st: Stat, item: DirItem) -> bool:
    return st.is_dir and st.dev == item.dev and st.ino == item.ino


def locate(paths: Iterable[bytes], dir_items: Iterable[DirItem], ops,
           match: Callable[[Stat, DirItem], bool] = default_match) -> dict[bytes, bytes | None]:
    """Where each reference-layout directory path is now (None: not found).

    Works top-down: a renamed directory is looked for in its already-located parent under
    each of its candidate names, so items inside a directory sitting at its temp name are found.
    """
    items = {os.path.normpath(i.ref_path): i for i in dir_items}
    memo: dict[bytes, bytes | None] = {b"/": b"/"}

    def current(p: bytes) -> bytes | None:
        if p in memo:
            return memo[p]
        parent, name = os.path.split(p)
        cp = current(parent)
        if cp is None:
            memo[p] = None
            return None
        item = items.get(p)
        if item is None:
            memo[p] = os.path.join(cp, name)
            return memo[p]
        found = None
        try:
            fd = ops.open_dir(cp)
        except OSError:
            memo[p] = None
            return None
        try:
            for cand in item.names:
                st = ops.statx_or_none(fd, cand)
                if st is not None and match(st, item):
                    found = os.path.join(cp, cand)
                    break
        finally:
            ops.close(fd)
        memo[p] = found
        return found

    out = {}
    for p in sorted({os.path.normpath(x) for x in paths}, key=lambda x: x.count(b"/")):
        out[p] = current(p)
    return out

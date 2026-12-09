"""Imported rename pairs and names from clipboard lines (PLAN §4.3 step 0)."""

from __future__ import annotations

import csv
import io
import os

from .model import Selection, Snapshot


class PairsError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def _check_new(new: str, where: str, problems: list[str]) -> None:
    if not new:
        problems.append(f"{where}: the new name is empty")
    elif "/" in new:
        problems.append(f"{where}: the new name contains '/'")
    elif "\0" in new:
        problems.append(f"{where}: the new name contains a NUL character")


def _old_path(old: str, base_dir: bytes, where: str, problems: list[str]) -> bytes | None:
    b = os.fsencode(old)
    if not b:
        problems.append(f"{where}: the old name is empty")
        return None
    if b.startswith(b"/"):
        parent, base = os.path.split(b.rstrip(b"/") or b"/")
        if not base or base in (b".", b".."):
            problems.append(f"{where}: {old!r} does not name an item")
            return None
        return os.path.join(os.path.realpath(parent), base)
    if b"/" in b:
        problems.append(f"{where}: the old name must be an absolute path or a bare name")
        return None
    if b in (b".", b".."):
        problems.append(f"{where}: {old!r} does not name an item")
        return None
    return os.path.join(os.path.realpath(base_dir), b)


def parse_pairs(data: bytes, base_dir: bytes, fmt: str = "auto") -> dict[bytes, bytes]:
    """Parse a pairs file. All or nothing: any problem rejects the whole import (PairsError)."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise PairsError([f"the file is not UTF-8 (byte {e.start})"]) from None
    lines = text.splitlines()
    nonblank = [ln for ln in lines if ln.strip()]
    if fmt == "auto":
        fmt = "tab" if nonblank and all("\t" in ln for ln in nonblank) else \
              "pipe" if nonblank and all("|" in ln for ln in nonblank) else "csv"
    rows: list[tuple[int, list[str]]] = []
    if fmt == "csv":
        try:
            for rec in csv.reader(io.StringIO(text, newline=""), strict=True):
                rows.append((0, rec))
        except csv.Error as e:
            raise PairsError([f"CSV error: {e}"]) from None
        rows = [(i + 1, r) for i, (_, r) in enumerate(rows)]
    else:
        sep = "\t" if fmt == "tab" else "|"
        rows = [(i + 1, ln.split(sep)) for i, ln in enumerate(lines)]
    problems: list[str] = []
    out: dict[bytes, bytes] = {}
    for lineno, rec in rows:
        if not rec or all(not f.strip() for f in rec):
            continue
        where = f"line {lineno}"
        if len(rec) != 2:
            problems.append(f"{where}: expected 2 fields, found {len(rec)}")
            continue
        old, new = rec
        _check_new(new, where, problems)
        p = _old_path(old, base_dir, where, problems)
        if p is None:
            continue
        if p in out:
            problems.append(f"{where}: {old!r} appears twice")
            continue
        out[p] = os.fsencode(new)
    if problems:
        raise PairsError(problems)
    if not out:
        raise PairsError(["the file contains no pairs"])
    return out


def match_pairs(pairs: dict[bytes, bytes], snapshot: Snapshot) -> tuple[list[int], list[bytes]]:
    """(entry ids that have a pair, old paths that match no listed entry)."""
    paths = {snapshot.path_of(e): e.id for e in snapshot.entries}
    matched = [paths[p] for p in pairs if p in paths]
    unmatched = [p for p in pairs if p not in paths]
    return matched, unmatched


def bind_lines(text: str, snapshot: Snapshot, selection: Selection) -> dict[bytes, bytes]:
    """Names from clipboard lines, bound to the selected entries in their visible order now."""
    if text.endswith("\r\n"):
        text = text[:-2]
    elif text.endswith("\n"):
        text = text[:-1]
    lines = [ln[:-1] if ln.endswith("\r") else ln for ln in text.split("\n")]
    problems = []
    if len(lines) != len(selection):
        problems.append(f"{len(lines)} lines for {len(selection)} selected items")
    for i, ln in enumerate(lines):
        _check_new(ln, f"line {i + 1}", problems)
    if problems:
        raise PairsError(problems)
    return {snapshot.path_of(snapshot.entries[eid]): os.fsencode(ln) for eid, ln in zip(selection, lines)}

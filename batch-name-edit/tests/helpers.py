"""In-memory snapshots for pure tests (no disk)."""

from __future__ import annotations

import os

from batch_name_edit.engine.model import (CaseRule, DirRef, FileEntry, FrozenContext, IdentityStrength, Kind,
                                          NameRules, Recipe, Snapshot, Step, Volume)
from batch_name_edit.engine.pipeline import evaluate

VOL = Volume(1, "tmpfs", b"/", "tmpfs", None, 0, True, None, IdentityStrength.STRONG, NameRules.POSIX, True, False)
T0 = 1_700_000_000 * 10**9  # 2023-11-14T22:13:20Z


def snapshot(*dirs: tuple[bytes, list], case_rule=CaseRule.SENSITIVE, extra_listing=None) -> Snapshot:
    """dirs: (dir_path, [name | (name, kind) | (name, kind, dict-of-field-overrides)]).

    The directory listing holds every entry name plus ``extra_listing[dir_path]`` (unlisted names).
    """
    drefs, entries = [], []
    for di, (path, items) in enumerate(dirs):
        norm = []
        for it in items:
            if isinstance(it, (bytes, str)):
                it = (it, Kind.FILE, {})
            elif len(it) == 2:
                it = (it[0], it[1], {})
            name = it[0] if isinstance(it[0], bytes) else os.fsencode(it[0])
            norm.append((name, it[1], it[2]))
        listing = {n: ("dir" if k is Kind.DIR else "file") for n, k, _ in norm}
        for n in (extra_listing or {}).get(path, []):
            listing[n if isinstance(n, bytes) else os.fsencode(n)] = "file"
        key_rule = case_rule
        drefs.append(DirRef(di, path, VOL, 1, 100 + di, case_rule, key_rule, NameRules.POSIX, 255, listing,
                            True, False, False))
        for name, kind, over in norm:
            f = dict(id=len(entries), dir_id=di, name=name, text=os.fsdecode(name), kind=kind, dev=1,
                     ino=1000 + len(entries), size=10, mtime_ns=T0, atime_ns=T0 + 10**9, btime_ns=None,
                     nlink=1, mode=0o100644, uid=1000, link_target=None, depth=0, rel_dir=b"",
                     is_mountpoint=False, has_mount_below=False, immutable=False)
            f.update(over)
            entries.append(FileEntry(**f))
    return Snapshot("snap-test", T0, (VOL,), tuple(drefs), tuple(entries))


def ctx(**kw) -> FrozenContext:
    base = dict(now_ns=T0, tz="UTC")
    base.update(kw)
    return FrozenContext(**base)


def run(names, *steps, options=None, context=None, select=None, dirpath=b"/data/photos", **snapkw) -> list[str]:
    """New names of ``names`` after the given steps, all selected in order."""
    snap = snapshot((dirpath, list(names)), **snapkw)
    sel = tuple(range(len(snap.entries))) if select is None else tuple(select)
    rec = Recipe(tuple(s if isinstance(s, Step) else Step(s[0], True, s[1]) for s in steps), options or {})
    pv = evaluate(snap, rec, context or ctx(), sel)
    return [r.new_text for r in pv.rows]


def preview(names, *steps, options=None, context=None, select=None, dirpath=b"/data/photos", **snapkw):
    snap = snapshot((dirpath, list(names)), **snapkw)
    sel = tuple(range(len(snap.entries))) if select is None else tuple(select)
    rec = Recipe(tuple(s if isinstance(s, Step) else Step(s[0], True, s[1]) for s in steps), options or {})
    return snap, evaluate(snap, rec, context or ctx(), sel)

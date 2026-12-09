"""Current names -> desired names => ordered rename steps (PLAN §5.4).

Generic (I5): forward runs, rollback, finish and undo differ only in the "current" and
"desired" columns. Within a directory the key map is injective (validated), so the
dependency graph consists of simple paths and simple cycles only:

- path: run from the free end backwards, all DIRECT;
- cycle: the first member in visible order goes TO_TEMP, the rest run as a path, FROM_TEMP last;
- same-key rename (case/normalisation only): TO_TEMP, FROM_TEMP.

Directories are processed deepest first, so plan-time paths stay valid during a forward run.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from dataclasses import dataclass, field
from typing import Callable, Iterable

from .fsinfo import name_key
from .model import CaseRule, Kind, Preview, Snapshot, Volume
from .validate import required_acks

DIRECT, TO_TEMP, FROM_TEMP = "direct", "to_temp", "from_temp"
TEMP_PREFIX = b"batch-name-edit-tmp-"
_TOKEN = object()


class PlanError(ValueError):
    pass


@dataclass(frozen=True)
class PlanDir:
    d: int
    path: bytes
    mnt_id: int
    dev: int
    ino: int
    case_rule: CaseRule
    key_rule: CaseRule
    name_rules: str
    entry_count: int


@dataclass(frozen=True)
class PlanItem:
    i: int
    d: int
    old: bytes
    new: bytes
    kind: Kind
    dev: int
    ino: int
    size: int
    mtime_ns: int
    nlink: int
    link_target: bytes | None
    entry_id: int
    # Names that shared a collision key with the old name when it was planned (they coexisted,
    # e.g. NFC and NFD spellings on a filesystem that keeps both), and names that may share a
    # key with the new name (only ever set when the new name is an earlier old name: undo).
    old_peers: tuple[bytes, ...] = ()
    new_peers: tuple[bytes, ...] = ()


@dataclass(frozen=True)
class PlanStep:
    s: int
    i: int
    d: int
    from_: bytes
    to: bytes
    kind: str
    strict: bool


@dataclass(frozen=True)
class OperationPlan:
    batch_id: str
    kind: str                       # rename | rollback | undo | finish
    parent_batch: str | None
    preview_id: str | None
    volumes: tuple[Volume, ...]
    dirs: tuple[PlanDir, ...]
    items: tuple[PlanItem, ...]
    steps: tuple[PlanStep, ...]
    uses_dir_count: bool
    plan_hash: str
    _token: object = field(default=None, repr=False, compare=False)

    def __post_init__(self):
        if self._token is not _TOKEN:
            raise TypeError("OperationPlan is built only by planner.build_plan / plan_batch")


@dataclass(frozen=True)
class Move:
    item: int
    d: int
    cur: bytes
    want: bytes


_SUFFIX = "bcdefghijklmnopqrstuvwxyz"


def _suffix(n: int) -> str:
    """1 -> b, 2 -> c, ..., 25 -> z, 26 -> bb, ... (deterministic, never 'a')."""
    out = ""
    while n > 0:
        n, r = divmod(n - 1, len(_SUFFIX))
        out = _SUFFIX[r] + out
    return out


def temp_name(batch_id: str, seq: int, taken: Callable[[bytes], bool]) -> bytes:
    """``batch-name-edit-tmp-<batch first 8 hex>-<seq>``; ``-b``, ``-c``... appended while taken."""
    base = TEMP_PREFIX + batch_id.replace("-", "")[:8].encode() + b"-" + str(seq).encode()
    name, n = base, 0
    while taken(name):
        n += 1
        if n > 10_000:
            raise PlanError("no free temporary name")
        name = base + b"-" + _suffix(n).encode()
    return name


def order_dir(moves: list[Move], key: Callable[[bytes], object], occupied: set, batch_id: str,
              next_seq: Callable[[], int]) -> list[tuple[Move, bytes, bytes, str, bool]]:
    """Order the moves of ONE directory. Returns (move, from, to, kind, in_cycle) tuples."""
    holder = {}
    for m in moves:
        k = key(m.cur)
        if k in holder:
            raise PlanError("two items hold the same name key")
        holder[k] = m
    wanted = {}
    for m in moves:
        k = key(m.want)
        if k in wanted:
            raise PlanError("two items want the same name key")
        wanted[k] = m

    def blocker(m: Move) -> Move | None:
        return holder.get(key(m.want))

    out: list[tuple[Move, bytes, bytes, str, bool]] = []
    done: set[int] = set()
    batch_keys = set(holder) | set(wanted)
    for m in moves:
        if m.item in done:
            continue
        chain = [m]
        x = blocker(m)
        while x is not None and x.item not in done and x not in chain:
            chain.append(x)
            x = blocker(x)
        if x is not None and x in chain:
            if x is not m:
                raise PlanError("inconsistent move graph")  # excluded by injectivity
            tmp = temp_name(batch_id, next_seq(), lambda n: key(n) in occupied or key(n) in batch_keys)
            occupied.add(key(tmp))
            out.append((m, m.cur, tmp, TO_TEMP, True))
            for y in reversed(chain[1:]):
                out.append((y, y.cur, y.want, DIRECT, True))
            out.append((m, tmp, m.want, FROM_TEMP, True))
            done.update(y.item for y in chain)
        else:
            for y in reversed(chain):
                out.append((y, y.cur, y.want, DIRECT, False))
            done.update(y.item for y in chain)
    return out


def plan_steps(moves: Iterable[Move], dirs: dict[int, PlanDir], listing_keys: Callable[[int], set],
               weak: Callable[[int], bool], shared_inode: set[int], batch_id: str) -> list[PlanStep]:
    """Generic planner: moves (visible order) -> ordered steps, deepest directory first."""
    by_dir: dict[int, list[Move]] = {}
    for m in moves:
        if m.cur != m.want:
            by_dir.setdefault(m.d, []).append(m)
    order = sorted(by_dir, key=lambda d: (-dirs[d].path.rstrip(b"/").count(b"/"), by_dir[d][0].item))
    seq = [0]

    def next_seq() -> int:
        seq[0] += 1
        return seq[0]

    steps: list[PlanStep] = []
    for d in order:
        rule = dirs[d].key_rule
        key = lambda b, rule=rule: name_key(b, rule)  # noqa: E731
        occupied = set(listing_keys(d))
        for m, a, b, kind, in_cycle in order_dir(by_dir[d], key, occupied, batch_id, next_seq):
            strict = in_cycle or weak(d) or m.item in shared_inode
            steps.append(PlanStep(len(steps) + 1, m.item, d, a, b, kind, strict))
    return steps


def _b(x: bytes) -> str:
    try:
        return "u:" + x.decode("utf-8")
    except UnicodeDecodeError:
        return "b:" + x.hex()


def plan_hash(batch_id, kind, parent, preview_id, dirs, items, steps) -> str:
    doc = {
        "batch_id": batch_id, "kind": kind, "parent": parent, "preview_id": preview_id,
        "dirs": [[d.d, _b(d.path), d.mnt_id, d.dev, d.ino, d.case_rule.value, d.key_rule.value, d.name_rules,
                  d.entry_count] for d in dirs],
        "items": [[i.i, i.d, _b(i.old), _b(i.new), i.kind.value, i.dev, i.ino, i.size, i.mtime_ns, i.nlink,
                   None if i.link_target is None else _b(i.link_target)]
                  + ([[_b(x) for x in i.old_peers], [_b(x) for x in i.new_peers]] if i.old_peers or i.new_peers else [])
                  for i in items],
        "steps": [[s.s, s.i, s.d, _b(s.from_), _b(s.to), s.kind, s.strict] for s in steps],
    }
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def make_plan(batch_id, kind, parent, preview_id, volumes, dirs, items, steps, uses_dir_count) -> OperationPlan:
    h = plan_hash(batch_id, kind, parent, preview_id, dirs, items, steps)
    return OperationPlan(batch_id, kind, parent, preview_id, tuple(volumes), tuple(dirs), tuple(items),
                         tuple(steps), uses_dir_count, h, _TOKEN)


def build_plan(snapshot: Snapshot, preview: Preview, acks: Iterable[str] = (), batch_id: str | None = None) -> OperationPlan:
    """The only way from a preview to an executable plan."""
    if not preview.validated:
        raise PlanError("the preview has not been validated")
    if preview.snapshot_id != snapshot.snapshot_id:
        raise PlanError("the preview belongs to a different scan")
    if preview.has_errors:
        raise PlanError("the preview has errors; nothing can be renamed")
    missing = required_acks(preview) - set(acks)
    if missing:
        raise PlanError("needs acknowledgement: " + ", ".join(sorted(missing)))
    changed = [r for r in preview.rows if r.changed]
    if not changed:
        raise PlanError("nothing to rename")
    batch_id = batch_id or str(uuid.uuid4())

    dir_ids = sorted({snapshot.entries[r.entry_id].dir_id for r in changed})
    dmap: dict[int, PlanDir] = {}
    for di in dir_ids:
        d = snapshot.dirs[di]
        dmap[di] = PlanDir(di, d.path, d.volume.mnt_id, d.dev, d.ino, d.case_rule, d.key_rule,
                           d.name_rules.value, len(d.listing))
    items = []
    moves = []
    keyed: dict[int, dict] = {}
    for di in dir_ids:
        d = snapshot.dirs[di]
        g: dict = {}
        for n in d.listing:
            g.setdefault(name_key(n, d.key_rule), []).append(n)
        keyed[di] = g
    for r in changed:
        e = snapshot.entries[r.entry_id]
        rule = snapshot.dirs[e.dir_id].key_rule
        peers = tuple(sorted(n for n in keyed[e.dir_id].get(name_key(e.name, rule), ()) if n != e.name))
        it = PlanItem(len(items), e.dir_id, e.name, r.new_bytes, e.kind, e.dev, e.ino, e.size, e.mtime_ns,
                      e.nlink, e.link_target, e.id, peers)
        items.append(it)
        moves.append(Move(it.i, it.d, it.old, it.new))
    inode_count: dict[tuple[int, int], int] = {}
    for it in items:
        inode_count[(it.dev, it.ino)] = inode_count.get((it.dev, it.ino), 0) + 1
    shared = {it.i for it in items if inode_count[(it.dev, it.ino)] > 1}

    def listing_keys(di: int) -> set:
        d = snapshot.dirs[di]
        return {name_key(n, d.key_rule) for n in d.listing}

    def weak(di: int) -> bool:      # every step strict (op synced, folder synced) on these volumes
        v = snapshot.dirs[di].volume
        return v.identity.value == "WEAK" or not v.journaled

    steps = plan_steps(moves, dmap, listing_keys, weak, shared, batch_id)
    vols = {snapshot.dirs[di].volume.mnt_id: snapshot.dirs[di].volume for di in dir_ids}
    return make_plan(batch_id, "rename", None, preview.preview_id, vols.values(), dmap.values(), items, steps,
                     preview.uses_dir_count)


def simulate(names: dict[int, set[bytes]], steps: Iterable[PlanStep], key_rule: dict[int, CaseRule]) -> dict[int, set[bytes]]:
    """Apply steps to per-directory name sets with kernel no-replace semantics (test oracle).

    A target is refused when ANY present name has its key - including the source itself,
    which is what a folding filesystem does for a case-only rename.
    """
    out = {d: set(v) for d, v in names.items()}
    for s in steps:
        rule = key_rule[s.d]
        cur = out[s.d]
        if s.from_ not in cur:
            raise AssertionError(f"step {s.s}: {s.from_!r} is not there")
        k = name_key(s.to, rule)
        if any(name_key(n, rule) == k for n in cur):
            raise AssertionError(f"step {s.s}: {s.to!r} is taken")
        cur.discard(s.from_)
        cur.add(s.to)
    return out


__all__ = ["DIRECT", "FROM_TEMP", "Move", "OperationPlan", "PlanDir", "PlanError", "PlanItem", "PlanStep",
           "TEMP_PREFIX", "TO_TEMP", "build_plan", "make_plan", "order_dir", "plan_steps", "simulate", "temp_name"]

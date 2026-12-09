"""Interrupted batches: find them, work out where every item is, offer a way out (PLAN §5.10).

Also the position model used by undo (§5.15): a batch and everything that ran on its items
afterwards (its rollback, recovery runs, undos) form a *family*. Folding their journals in
creation order gives each item's expected current name; the disk then confirms it:

- every journal is self-contained: its items' ``old`` names are where they were when it
  started, its op log says what happened after that;
- an op without ``ok``/``fail`` is resolved by the next op on the same item (the executor
  verified the item at that op's source) or, for the last one, by which of from / to exists
  (``to`` was free before the rename);
- items on WEAK volumes and items sharing an inode are placed by the log only; other items
  are found by identity among every name the family could have given them (fast steps may
  have run beyond the last durable record, or been lost by a power cut);
- directories are located top-down (``paths.locate``), so items inside a directory that sits
  at its temporary name are found.

Nothing here renames anything except through ``executor.execute`` of a new journaled batch.
Nothing is automatic except classification.
"""

from __future__ import annotations

import base64
import os
import uuid
from dataclasses import dataclass, field, replace
from typing import Iterable

from . import journal as J
from .executor import ExecOptions, RunReport, execute, identity_ok, real_volume_check
from .fsinfo import name_key
from .locks import exec_lock
from .model import CaseRule, IdentityStrength, Kind, NameRules, Volume
from .paths import DirItem, locate
from .planner import Move, PlanDir, PlanItem, make_plan, plan_steps
from .sysops import REAL, Stat

# A family whose root has one of these is unresolved: no final state (the process died),
# stopped by a signal (§5.11: recovery offers it at next start), a rollback that could not
# finish, or set aside by the user (listed, but not blocking).
OPEN_STATES = (None, "interrupted", "rollback_incomplete", "set_aside")


class RecoveryError(RuntimeError):
    pass


# --- reading journals -------------------------------------------------------------------------


@dataclass
class Op:
    n: int
    s: int
    rev: bool
    status: str | None = None     # ok | fail | None (unknown)
    lost: bool = False            # an unrecognised entry was found at the target after this op


@dataclass
class Batch:
    path: bytes
    jd: J.JournalData
    header: dict
    volumes: dict[int, dict]
    dirs: dict[int, dict]
    items: dict[int, dict]
    steps: dict[int, dict]
    ops: list[Op]
    log_damaged: bool

    @property
    def batch_id(self) -> str:
        return self.header["batch_id"]

    @property
    def kind(self) -> str:
        return self.header.get("kind", "rename")

    @property
    def parent(self) -> str | None:
        return self.header.get("parent_batch")

    @property
    def created(self) -> float:
        return float(self.header.get("created_utc", 0))

    @property
    def state(self) -> str | None:
        return self.jd.final_state

    @property
    def plan_complete(self) -> bool:
        return self.jd.plan_complete

    @property
    def unrecoverable(self) -> bool:
        return self.jd.corrupt_line is not None and self.jd.corrupt_in_plan


def load(path: bytes) -> Batch | None:
    """Parse one journal. None if not even its header is readable."""
    try:
        jd = J.read(path)
    except OSError:
        return None
    if jd.header is None:
        return None
    vols, dirs, items, steps, ops = {}, {}, {}, {}, {}
    order: list[Op] = []
    for r in jd.records:
        t = r.get("t")
        if t == "volume":
            v = dict(r)
            v["mountpoint"] = J.get(r, "mountpoint")
            vols[r["v"]] = v
        elif t == "dir":
            d = dict(r)
            d["path"] = J.get(r, "path")
            dirs[r["d"]] = d
        elif t == "item":
            it = dict(r)
            for k in ("old", "new", "link_target"):
                it[k] = J.get(r, k)
            for k in ("old_peers", "new_peers"):
                it[k] = tuple(base64.b64decode(x, validate=True) for x in r.get(k + "_b64", ()))
            items[r["i"]] = it
        elif t == "step":
            s = dict(r)
            s["from"] = J.get(r, "from")
            s["to"] = J.get(r, "to")
            steps[r["s"]] = s
        elif t == "op":
            op = Op(r["n"], r["s"], bool(r["rev"]))
            ops[op.n] = op
            order.append(op)
        elif t in ("ok", "fail") and r.get("n") in ops:
            ops[r["n"]].status = t
        elif t == "note" and r.get("what") == "unrecognised" and r.get("n") in ops:
            ops[r["n"]].lost = True
    damaged = jd.corrupt_line is not None and not jd.corrupt_in_plan
    return Batch(path, jd, jd.header, vols, dirs, items, steps, [] if damaged else order, damaged)


def unreadable_journals() -> list[bytes]:
    """Journals without a readable header: reported, never silently dropped (PLAN §5.10)."""
    return [p for p in J.list_journals() if load(p) is None]


def load_all() -> list[Batch]:
    out = []
    for p in J.list_journals():
        b = load(p)
        if b is not None:
            out.append(b)
    return out


# --- families -----------------------------------------------------------------------------------


@dataclass
class Family:
    root: Batch
    members: list[Batch]          # root first, then every descendant in creation order
    running: bool = False

    @property
    def batch_id(self) -> str:
        return self.root.batch_id


def _descendants(root: Batch, by_parent: dict[str, list[Batch]]) -> list[Batch]:
    out, todo = [], [root]
    while todo:
        b = todo.pop()
        for c in by_parent.get(b.batch_id, []):
            out.append(c)
            todo.append(c)
    return sorted(out, key=lambda b: b.created)


def family_for(batch_id: str, batches: list[Batch] | None = None) -> Family:
    batches = load_all() if batches is None else batches
    by_id = {b.batch_id: b for b in batches}
    if batch_id not in by_id:
        raise RecoveryError(f"no journal for batch {batch_id}")
    by_parent: dict[str, list[Batch]] = {}
    for b in batches:
        if b.parent:
            by_parent.setdefault(b.parent, []).append(b)
    root = by_id[batch_id]
    members = [root] + _descendants(root, by_parent)
    return Family(root, members, any(J.is_locked(m.path) for m in members))


def unresolved_families(include_set_aside: bool = True, batches: list[Batch] | None = None) -> list[Family]:
    """Families whose root has no final state (or was set aside). Running ones are excluded."""
    batches = load_all() if batches is None else batches
    by_id = {b.batch_id: b for b in batches}
    out = []
    for b in batches:
        if b.state not in OPEN_STATES:
            continue
        if b.state == "set_aside" and not include_set_aside:
            continue
        p = by_id.get(b.parent) if b.parent else None
        if p is not None and p.state in OPEN_STATES:
            continue                    # part of its parent's family
        if not b.plan_complete and not b.unrecoverable:
            if not include_set_aside:
                continue                # no step can have run: never blocks (§5.10 step 2)
        f = family_for(b.batch_id, batches)
        if f.running:
            continue
        out.append(f)
    return sorted(out, key=lambda f: f.root.created)


# --- where each item should be --------------------------------------------------------------------


@dataclass
class Track:
    i: int
    pos: bytes                     # expected name by the log
    alt: bytes | None = None       # the op's source, if its outcome is unknown (pos is its target)
    log_only: bool = False         # WEAK volume or shared inode: identity cannot tell look-alikes apart
    last_strict: bool = False
    lost: bool = False
    unknown_log: bool = False      # a member's op log is damaged and this item had steps in it
    names: list[bytes] = field(default_factory=list)

    def add(self, *ns: bytes | None) -> None:
        for n in ns:
            if n is not None and n not in self.names:
                self.names.append(n)


def track(fam: Family) -> dict[int, Track]:
    root = fam.root
    weak_v = {v for v, rec in root.volumes.items() if rec.get("identity") == IdentityStrength.WEAK.value}
    count: dict[tuple[int, int], int] = {}
    for it in root.items.values():
        count[(it["dev"], it["ino"])] = count.get((it["dev"], it["ino"]), 0) + 1
    tr: dict[int, Track] = {}
    for i, it in root.items.items():
        t = Track(i, it["old"])
        t.log_only = root.dirs[it["d"]]["v"] in weak_v or count[(it["dev"], it["ino"])] > 1
        t.add(it["old"], it["new"])
        tr[i] = t
    for b in fam.members:
        if not b.plan_complete:
            continue
        for i, it in b.items.items():
            if i in tr:
                tr[i].pos, tr[i].alt = it["old"], None
                tr[i].add(it["old"], it["new"])
        for st in b.steps.values():
            if st["i"] in tr:
                tr[st["i"]].add(st["from"], st["to"])
                if b.log_damaged:
                    tr[st["i"]].unknown_log = True
        for op in b.ops:
            st = b.steps.get(op.s)
            if st is None or st["i"] not in tr:
                continue
            t = tr[st["i"]]
            frm, to = (st["to"], st["from"]) if op.rev else (st["from"], st["to"])
            t.last_strict = bool(st["strict"])
            if op.status == "ok":
                t.pos, t.alt = to, None
            elif op.status == "fail":
                t.pos, t.alt = frm, None
            else:
                t.pos, t.alt = to, frm
            if op.lost:
                t.lost = True
    return tr


# --- assessment -----------------------------------------------------------------------------------


@dataclass
class Placed:
    i: int
    old: bytes                    # the family root's names
    new: bytes
    kind: Kind
    dir_ref: bytes                # the folder's path when the root batch was planned
    dir_now: bytes | None         # where that folder is now
    at: bytes | None              # the item's name now (None: not found)
    why: str = ""

    @property
    def found(self) -> bool:
        return self.at is not None


@dataclass
class Assessment:
    family: Family
    classification: str           # abandoned | unrecoverable | untouched | done | consistent | inconsistent | volume_missing
    items: dict[int, Placed]
    reasons: list[str] = field(default_factory=list)
    blocked_back: dict[int, str] = field(default_factory=dict)      # item -> why it cannot go back
    blocked_forward: dict[int, str] = field(default_factory=dict)   # item -> why it cannot go forward
    _dirs: dict[int, tuple[bytes, Stat, list[bytes]]] = field(default_factory=dict, repr=False)
    _ident: dict[int, PlanItem] = field(default_factory=dict, repr=False)

    @property
    def can_undo(self) -> bool:
        return self.classification in ("consistent", "done") and not self.blocked_back

    @property
    def can_finish(self) -> bool:
        return self.classification in ("consistent", "untouched") and not self.blocked_forward

    @property
    def restorable(self) -> list[int]:
        return _safe_subset(self)


def _vol(rec: dict) -> Volume:
    return Volume(rec["v"], rec["fstype"], rec.get("mountpoint") or b"", "", rec.get("uuid"), rec.get("fsid") or 0,
                  True, None, IdentityStrength(rec["identity"]), NameRules(rec["name_rules"]),
                  bool(rec.get("journaled_fs")), False)


def assess(fam: Family, opts: ExecOptions | None = None) -> Assessment:
    """Locate and verify every item of the family's root batch. Reads only."""
    opts = opts or ExecOptions()
    ops = opts.ops
    root = fam.root
    if root.unrecoverable:
        return Assessment(fam, "unrecoverable", {}, [
            "the journal is damaged in its plan section; this batch cannot be recovered by the program. "
            "Temporary names start with 'batch-name-edit-tmp-'."])
    if not root.plan_complete:
        return Assessment(fam, "abandoned", {}, ["the batch never started: nothing was renamed"])
    vcheck = opts.volume_check
    if vcheck is None and ops is REAL:
        vcheck = real_volume_check()
    tr = track(fam)
    weak_v = {v for v, rec in root.volumes.items() if rec.get("identity") == IdentityStrength.WEAK.value}

    # 1. device numbers may change across a remount or reboot: map them through folders that
    #    are where they were and still have their inode number (strong volumes only).
    devmap: dict[int, int] = {}
    for d in sorted(root.dirs.values(), key=lambda d: d["path"].count(b"/")):
        if d["v"] in weak_v or d["dev"] in devmap:
            continue
        st = _stat_path(ops, d["path"])
        if st is not None and st.is_dir and st.ino == d["ino"]:
            devmap[d["dev"]] = st.dev

    def ident(i: int) -> PlanItem:
        it = root.items[i]
        return PlanItem(i, it["d"], it["old"], it["new"], Kind(it["kind"]), devmap.get(it["dev"], it["dev"]),
                        it["ino"], it["size"], it["mtime_ns"], it["nlink"], it["link_target"], -1)

    # 2. locate folders top-down; folders renamed by the family are matched by identity
    dir_items = []
    for i, it in root.items.items():
        if Kind(it["kind"]) is not Kind.DIR:
            continue
        t = tr[i]
        names = tuple(_candidates(t))
        weak = root.dirs[it["d"]]["v"] in weak_v
        dir_items.append(DirItem(os.path.join(root.dirs[it["d"]]["path"], it["old"]), names,
                                 devmap.get(it["dev"], it["dev"]) if not weak else -1, it["ino"]))
    weak_items = {di.ref_path for di in dir_items if di.dev == -1}

    def match(st: Stat, item: DirItem) -> bool:
        if not st.is_dir:
            return False
        return item.ref_path in weak_items or (st.dev == item.dev and st.ino == item.ino)

    refs = [d["path"] for d in root.dirs.values()] + [di.ref_path for di in dir_items]
    where = locate(refs, dir_items, ops, match)

    asm = Assessment(fam, "consistent", {})
    asm._ident = {i: ident(i) for i in root.items}
    # 3. each folder: open, check it is the planned one and on the planned volume
    missing_vol: list[str] = []
    for dn, d in root.dirs.items():
        now = where.get(os.path.normpath(d["path"]))
        if now is None:
            continue
        try:
            fd = ops.open_dir(now)
        except OSError:
            continue
        try:
            st = ops.statx(fd, b"")
            weak = d["v"] in weak_v
            if not st.is_dir or (not weak and (st.dev, st.ino) != (devmap.get(d["dev"], d["dev"]), d["ino"])):
                continue
            if vcheck is not None:
                why = vcheck(fd, _vol(root.volumes[d["v"]]))
                if why:
                    missing_vol.append(f"{os.fsdecode(now)}: {why}")
                    continue
            asm._dirs[dn] = (now, st, [n for n, _ in ops.list_dir(fd)])
        finally:
            ops.close(fd)
    if missing_vol:
        asm.classification = "volume_missing"
        asm.reasons = missing_vol + ["plug the drive in, or set the batch aside"]

    # 4. place every item
    claimed: dict[tuple[int, bytes], int] = {}
    for i, it in sorted(root.items.items()):
        d = it["d"]
        p = Placed(i, it["old"], it["new"], Kind(it["kind"]), root.dirs[d]["path"], None, None)
        asm.items[i] = p
        if d not in asm._dirs:
            p.why = "its folder was not found" if not missing_vol else "its drive is not available"
            continue
        p.dir_now = asm._dirs[d][0]
        t = tr[i]
        if p.kind is Kind.DIR:
            found = where.get(os.path.normpath(os.path.join(p.dir_ref, it["old"])))
            if found is not None and os.path.dirname(found) == p.dir_now:
                p.at = os.path.basename(found)
            else:
                p.why = "the folder is not at any name the batch gave it"
        else:
            p.at, p.why = _place(ops, p.dir_now, t, asm._ident[i], root.dirs[d]["v"] in weak_v)
        if p.at is not None:
            k = (d, name_key(p.at, CaseRule(root.dirs[d]["key_rule"])))
            if k in claimed:
                p.why = "two batch items appear to be at the same name"
                asm.items[claimed[k]].at = None
                asm.items[claimed[k]].why = p.why
                p.at = None
            else:
                claimed[k] = i

    lost = [p for p in asm.items.values() if not p.found]
    if asm.classification == "volume_missing":
        return asm
    if lost:
        asm.classification = "inconsistent"
        asm.reasons = [f"{os.fsdecode(p.old)}: {p.why}" for p in lost]
    elif all(p.at == p.old for p in asm.items.values()):
        asm.classification = "untouched"
    elif all(p.at == p.new for p in asm.items.values()):
        asm.classification = "done"
    asm.blocked_back = _blockers(asm, lambda p: p.old, "old_peers")
    asm.blocked_forward = _blockers(asm, lambda p: p.new, "new_peers")
    if asm.classification == "consistent" and (asm.blocked_back or asm.blocked_forward):
        asm.classification = "inconsistent"
        asm.reasons = [f"{os.fsdecode(asm.items[i].old)}: {w}" for i, w in
                       sorted({**asm.blocked_forward, **asm.blocked_back}.items())]
    return asm


def _candidates(t: Track) -> list[bytes]:
    if t.log_only and not t.lost and not t.unknown_log:
        return [t.pos] + ([t.alt] if t.alt is not None else [])
    first = [t.pos] + ([t.alt] if t.alt is not None else [])
    return first + [n for n in t.names if n not in first]


def _stat_path(ops, path: bytes) -> Stat | None:
    try:
        fd = ops.open_dir(path)
    except OSError:
        return None
    try:
        return ops.statx(fd, b"")
    finally:
        ops.close(fd)


def _place(ops, dir_now: bytes, t: Track, it: PlanItem, weak: bool) -> tuple[bytes | None, str]:
    try:
        fd = ops.open_dir(dir_now)
    except OSError as e:
        return None, f"cannot open its folder ({e.strerror})"
    try:
        if t.log_only and (t.lost or t.unknown_log):
            return None, ("the journal does not say where it is and it cannot be told apart from similar "
                          "files on this drive")
        for n in _candidates(t):
            st = ops.statx_or_none(fd, n)
            if identity_ok(ops, fd, n, st, it, weak):
                if t.log_only and n not in (t.pos, t.alt):
                    continue
                return n, ""
        return None, "it is not at any name the batch gave it, or it changed"
    finally:
        ops.close(fd)


def _blockers(asm: Assessment, want, peers_key: str) -> dict[int, str]:
    """Items whose target name (by key) is held by something that is not a batch item.

    Names that already shared the key with that name when the root batch was planned (its
    recorded peers) coexisted with it then and do not block.
    """
    root = asm.family.root
    out: dict[int, str] = {}
    by_dir: dict[int, list[Placed]] = {}
    for p in asm.items.values():
        by_dir.setdefault(root.items[p.i]["d"], []).append(p)
    for d, ps in by_dir.items():
        if d not in asm._dirs:
            continue
        rule = CaseRule(root.dirs[d]["key_rule"])
        ours = {p.at for p in ps if p.at is not None}      # exact names: a stranger may share a key
        held: dict = {}
        for n in asm._dirs[d][2]:
            held.setdefault(name_key(n, rule), []).append(n)
        for p in ps:
            if p.at is None or p.at == want(p):
                continue
            k = name_key(want(p), rule)
            peers = set(root.items[p.i][peers_key])
            others = [n for n in held.get(k, ()) if n not in peers and n not in ours]
            if others:
                out[p.i] = f"{os.fsdecode(others[0])!r} is now in the way"
    return out


def _safe_subset(asm: Assessment) -> list[int]:
    """Items that can go back to their old names on their own: found, not blocked by a stranger,
    and not waiting for a name held by a batch item that is staying where it is."""
    root = asm.family.root
    s = {p.i for p in asm.items.values() if p.found and p.at != p.old and p.i not in asm.blocked_back}
    changed = True
    while changed:
        changed = False
        for i in sorted(s):
            p = asm.items[i]
            d = root.items[i]["d"]
            rule = CaseRule(root.dirs[d]["key_rule"])
            k = name_key(p.old, rule)
            for q in asm.items.values():
                if q.i == i or q.i in s or root.items[q.i]["d"] != d:
                    continue
                if q.at is not None and name_key(q.at, rule) == k or q.at is None and name_key(q.old, rule) == k:
                    s.discard(i)
                    changed = True
                    break
    return sorted(s)


# --- acting -----------------------------------------------------------------------------------------


def build_moves_plan(asm: Assessment, targets: dict[int, bytes], kind: str, parent: str) -> object | None:
    """An OperationPlan moving found items from where they are now to ``targets``.

    Every other found item is included too, with old == new and no step: its journal then
    records where each item was when the run started, which settles any op whose outcome an
    earlier journal left open (e.g. two names of one inode). Pre-flight verifies them all.
    """
    root = asm.family.root
    for i in targets:
        if asm.items[i].at is None:
            raise RecoveryError(f"{os.fsdecode(asm.items[i].old)}: not found; it cannot be moved")
    moves = []
    dirs: dict[int, PlanDir] = {}
    items = []
    for i, p in sorted(asm.items.items()):
        if p.at is None:
            continue
        want = targets.get(i, p.at)
        d = root.items[i]["d"]
        rd = root.dirs[d]
        now, st, listing = asm._dirs[d]
        if d not in dirs:
            dirs[d] = PlanDir(d, now, rd["v"], st.dev, st.ino, CaseRule(rd["case_rule"]), CaseRule(rd["key_rule"]),
                              rd["name_rules"], len(listing))
        rit = root.items[i]
        cur_key = name_key(p.at, CaseRule(rd["key_rule"]))
        old_peers = tuple(sorted(n for n in listing if n != p.at and name_key(n, CaseRule(rd["key_rule"])) == cur_key))
        new_peers = rit["old_peers"] if want == rit["old"] else rit["new_peers"] if want == rit["new"] else ()
        items.append(replace(asm._ident[i], old=p.at, new=want, old_peers=old_peers, new_peers=new_peers))
        if p.at != want:
            moves.append(Move(i, d, p.at, want))
    if not moves:
        return None
    count: dict[tuple[int, int], int] = {}
    for it in root.items.values():
        count[(it["dev"], it["ino"])] = count.get((it["dev"], it["ino"]), 0) + 1
    shared = {i for i, it in root.items.items() if count[(it["dev"], it["ino"])] > 1}

    def listing_keys(d: int) -> set:
        rule = CaseRule(root.dirs[d]["key_rule"])
        return {name_key(n, rule) for n in asm._dirs[d][2]}

    def weak(d: int) -> bool:
        return root.volumes[root.dirs[d]["v"]]["identity"] == IdentityStrength.WEAK.value

    bid = str(uuid.uuid4())
    steps = plan_steps(moves, dirs, listing_keys, weak, shared, bid)
    vols = {root.dirs[d]["v"]: _vol(root.volumes[root.dirs[d]["v"]]) for d in dirs}
    return make_plan(bid, kind, parent, None, vols.values(), dirs.values(), items, steps, False)


@dataclass
class Outcome:
    action: str
    report: RunReport | None
    after: Assessment | None
    marked: str | None            # the final state written to the family's root, if any


def resolve(fam: Family, action: str, opts: ExecOptions | None = None) -> Outcome:
    """action: undo (the part that was done) | finish | restore_safe | set_aside | abandon."""
    opts = opts or ExecOptions()
    with exec_lock():
        fam = family_for(fam.batch_id)
        if fam.running:
            raise RecoveryError("this batch is still running in another window")
        if fam.root.state not in OPEN_STATES:
            raise RecoveryError("this batch is already resolved")
        if action == "set_aside":
            _mark(fam, "set_aside", root_only=True)
            return Outcome(action, None, None, "set_aside")
        asm = assess(fam, opts)
        if action == "abandon":
            if asm.classification not in ("abandoned", "untouched"):
                raise RecoveryError("items were renamed; choose undo, finish or set aside")
            _mark(fam, "abandoned")
            return Outcome(action, None, asm, "abandoned")
        if action == "undo":
            if not asm.can_undo and asm.classification != "untouched":
                raise RecoveryError("undo is not possible: " + "; ".join(asm.reasons or asm.blocked_back.values()))
            targets = {i: p.old for i, p in asm.items.items()}
        elif action == "finish":
            if not asm.can_finish and asm.classification != "done":
                raise RecoveryError("finishing is not possible: " + "; ".join(asm.reasons or asm.blocked_forward.values()))
            targets = {i: p.new for i, p in asm.items.items()}
        elif action == "restore_safe":
            ids = asm.restorable
            targets = {i: asm.items[i].old for i in ids}
        else:
            raise ValueError(action)
        # putting back the part that was done is a rollback of the interrupted batch (it is part of
        # that batch in History, never "the newest undo" that a plain undo would pick)
        plan = build_moves_plan(asm, targets, "finish" if action == "finish" else "rollback", fam.batch_id)
        rep = None
        if plan is not None:
            rep = execute(plan, replace(opts, take_lock=False, refuse_if_unresolved=False))
        after = assess(family_for(fam.batch_id), opts)
        marked = None
        if after.classification in ("untouched", "done"):
            marked = "rolled_back" if after.classification == "untouched" else "complete"
            _mark(family_for(fam.batch_id), marked)
        return Outcome(action, rep, after, marked)


def _mark(fam: Family, state: str, root_only: bool = False) -> None:
    """Append a final state to the root, and "superseded" to members left without one (their
    outcome is the root's)."""
    targets = [fam.root] if root_only else [m for m in fam.members if m is fam.root or m.state in OPEN_STATES]
    for m in targets:
        j = J.Journal.reopen(m.path)
        try:
            j.state(state if m is fam.root else "superseded", {})
        finally:
            j.close()


def mark_abandoned_trivial(batches: Iterable[Batch] | None = None) -> list[str]:
    """Journals that never got past their plan section: mark them abandoned (§5.10 step 2)."""
    out = []
    with exec_lock():
        for b in (load_all() if batches is None else batches):
            if b.state is None and not b.plan_complete and not b.unrecoverable and not J.is_locked(b.path):
                _mark(Family(b, [b]), "abandoned", root_only=True)
                out.append(b.batch_id)
    return out


__all__ = ["Assessment", "Batch", "Family", "Outcome", "Placed", "RecoveryError", "assess", "build_moves_plan",
           "family_for", "load", "load_all", "mark_abandoned_trivial", "resolve", "track", "unresolved_families",
           "unreadable_journals"]

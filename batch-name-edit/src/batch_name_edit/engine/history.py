"""History, undo / redo (PLAN §5.15) and journal retention (§9).

Undo of batch B = "items of B, from where B's family left them, back to B's old names". It is
planned with the generic planner from fresh disk state and runs as a new journaled batch
(kind ``undo``, ``parent_batch`` = B), so undoing an undo is redo. If any item fails the
pre-check, undo refuses as a whole; the caller may then ask for the items that still match.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field, replace

from . import journal as J
from .executor import ExecOptions, RunReport, execute
from .locks import exec_lock
from .model import IdentityStrength
from .recovery import OPEN_STATES, Assessment, Batch, RecoveryError, assess, build_moves_plan, family_for, load_all

RETENTION_DAYS = 90
RETENTION_COUNT = 500
WEAK_ACK = "WEAK_UNDO"


@dataclass
class Entry:
    batch_id: str
    kind: str
    parent: str | None
    created: float
    state: str | None
    counts: dict
    folders: list[bytes]
    items: int
    undone_by: str | None
    path: bytes


def _state_rec(b: Batch) -> dict:
    s = b.jd.of("state")
    return s[-1] if s else {}


def undone_by(batch_id: str, batches: list[Batch]) -> str | None:
    """A completed undo of this batch that has not itself been undone."""
    for u in sorted(batches, key=lambda b: b.created):
        if u.kind == "undo" and u.parent == batch_id and u.state == "complete" and undone_by(u.batch_id, batches) is None:
            return u.batch_id
    return None


def entries(batches: list[Batch] | None = None) -> list[Entry]:
    """Every batch, newest first. Rollback batches are listed too (they belong to their parent)."""
    batches = load_all() if batches is None else batches
    out = []
    for b in batches:
        out.append(Entry(b.batch_id, b.kind, b.parent, b.created, b.state, _state_rec(b).get("counts", {}),
                         sorted({d["path"] for d in b.dirs.values()}), len(b.items),
                         undone_by(b.batch_id, batches), b.path))
    return sorted(out, key=lambda e: e.created, reverse=True)


@dataclass
class UndoCheck:
    batch_id: str
    assessment: Assessment | None
    refusal: str | None = None                       # undo cannot be offered at all
    problems: dict[int, str] = field(default_factory=dict)   # item -> why it does not match
    matching: list[int] = field(default_factory=list)        # items that can be undone on their own
    to_move: int = 0
    needs_ack: set[str] = field(default_factory=set)

    @property
    def ok(self) -> bool:
        return self.refusal is None and not self.problems and self.to_move > 0


def check_undo(batch_id: str, opts: ExecOptions | None = None, batches: list[Batch] | None = None) -> UndoCheck:
    """The undo pre-check (§5.15), from fresh disk state. Reads only."""
    batches = load_all() if batches is None else batches
    fam = family_for(batch_id, batches)
    b = fam.root
    if b.state in OPEN_STATES:
        return UndoCheck(batch_id, None, "this batch was interrupted; resolve it from the recovery dialog")
    if b.kind == "rollback":
        return UndoCheck(batch_id, None, "this is the automatic rollback of another batch; undo that batch instead")
    u = undone_by(batch_id, batches)
    if u is not None:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(next(x.created for x in batches if x.batch_id == u)))
        return UndoCheck(batch_id, None, f"already undone on {when}; undo that undo to redo")
    if fam.running:
        return UndoCheck(batch_id, None, "a run on these items is still in progress")
    asm = assess(fam, opts)
    chk = UndoCheck(batch_id, asm)
    if asm.classification in ("unrecoverable", "abandoned"):
        chk.refusal = asm.reasons[0] if asm.reasons else "nothing to undo"
        return chk
    if asm.classification == "volume_missing":
        chk.refusal = "; ".join(asm.reasons)
        return chk
    for p in asm.items.values():
        if not p.found:
            chk.problems[p.i] = p.why
    for i, why in asm.blocked_back.items():
        chk.problems.setdefault(i, why)
    chk.matching = asm.restorable
    chk.to_move = sum(1 for p in asm.items.values() if p.found and p.at != p.old)
    if chk.to_move == 0 and not chk.problems:
        chk.refusal = "nothing to undo: every item already has its old name"
    if any(v.get("identity") == IdentityStrength.WEAK.value for v in b.volumes.values()):
        chk.needs_ack.add(WEAK_ACK)       # "matched by name, size and date"
    return chk


class UndoRefused(RecoveryError):
    def __init__(self, chk: UndoCheck):
        why = chk.refusal or "; ".join(f"item {i}: {w}" for i, w in sorted(chk.problems.items()))
        super().__init__(why)
        self.check = chk


def undo(batch_id: str, opts: ExecOptions | None = None, only_matching: bool = False,
         acks: set[str] | frozenset = frozenset()) -> RunReport:
    """Undo (or, for an undo batch, redo) a finished batch as a new journaled batch."""
    opts = opts or ExecOptions()
    with exec_lock():
        chk = check_undo(batch_id, opts)
        if chk.refusal is not None:
            raise UndoRefused(chk)
        if chk.problems and not only_matching:
            raise UndoRefused(chk)
        missing = chk.needs_ack - set(acks)
        if missing:
            chk.refusal = "needs acknowledgement: " + ", ".join(sorted(missing))
            raise UndoRefused(chk)
        asm = chk.assessment
        ids = chk.matching if chk.problems else [i for i, p in asm.items.items() if p.at != p.old]
        if not ids:
            chk.refusal = "no item can be undone on its own"
            raise UndoRefused(chk)
        plan = build_moves_plan(asm, {i: asm.items[i].old for i in ids}, "undo", batch_id)
        # an undo is a new batch: never while an interrupted batch is unresolved (§5.10 step 8)
        return execute(plan, replace(opts, take_lock=False, refuse_if_unresolved=True))


# --- retention ----------------------------------------------------------------------------------


def prune(now: float | None = None, days: int = RETENTION_DAYS, keep: int = RETENTION_COUNT) -> list[str]:
    """Delete old journals: older than ``days`` AND beyond the newest ``keep`` (whichever keeps more).

    Never: an unresolved or set-aside batch or anything in its family, a running batch, a file
    that is not one of our own ``<batch id>.jsonl`` journals.
    """
    now = time.time() if now is None else now
    with exec_lock():
        batches = load_all()
        protect: set[str] = set()
        by_id = {b.batch_id: b for b in batches}
        for b in batches:
            if b.state in OPEN_STATES:
                protect.update(m.batch_id for m in family_for(b.batch_id, batches).members)
                # and its ancestors: an unresolved run may be a child of an older batch
                p = by_id.get(b.parent) if b.parent else None
                while p is not None:
                    protect.add(p.batch_id)
                    p = by_id.get(p.parent) if p.parent else None
        newest = sorted(batches, key=lambda b: b.created, reverse=True)
        removed = []
        jdir = J.journal_dir()
        for idx, b in enumerate(newest):
            if idx < keep or now - b.created < days * 86400 or b.batch_id in protect:
                continue
            if J.is_locked(b.path):
                continue
            if os.path.dirname(b.path) != jdir or os.path.basename(b.path) != b.batch_id.encode() + b".jsonl":
                continue
            os.unlink(b.path)      # our own journal file only (structural rule: history.py alone may unlink)
            J.DURABLE.pop(b.path, None)
            removed.append(b.batch_id)
        return removed


def discard_unstarted(batch_id: str) -> bool:
    """Remove the journal of a batch whose journal could not be created (disk full).

    Called by the executor when ``Journal.create`` failed for a reason other than "already
    exists": the file holds at most part of a plan and no rename ever ran under it. Keeping it
    would only hold the state disk full. Removed only if it is our file in our journal folder,
    unlocked, and has no plan end and no record of anything done.
    """
    path = J.journal_path(batch_id)
    if os.path.dirname(path) != J.journal_dir() or J.is_locked(path):
        return False
    try:
        data = J.read(path)
    except (OSError, ValueError):
        return False
    if data.plan_complete or any(r.get("t") not in J.PLAN_RECORD_TYPES for r in data.records):
        return False
    os.unlink(path)      # our own journal file only (structural rule: history.py alone may unlink)
    J.DURABLE.pop(path, None)
    return True


__all__ = ["Entry", "UndoCheck", "UndoRefused", "WEAK_ACK", "check_undo", "discard_unstarted", "entries", "prune",
           "undo", "undone_by"]

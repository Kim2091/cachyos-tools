"""Runs an OperationPlan (PLAN §5.6-5.11). The only caller of the rename primitive.

Per step: identity check of the source -> ``op`` record (fdatasync if strict) -> renameat2
(RENAME_NOREPLACE) -> verify target identity and source gone -> fsync the directory (strict)
-> ``ok`` record. After each directory group the listing must contain every new name
byte-exactly. On failure: unwind the open cycle, then roll back (a new journaled batch that
reverses the completed steps in reverse order) or stop, by policy or by the caller's decision.
A file that is not positively identified as a batch item is never moved (I8).
"""

from __future__ import annotations

import errno as _errno
import os
import signal
import threading
import uuid
from dataclasses import dataclass, field, replace
from typing import Callable

from . import faults
from .fsinfo import FsInfo, name_key
from .journal import Journal, JournalError
from .locks import exec_lock
from .model import Kind, Volume
from .planner import DIRECT, FROM_TEMP, TO_TEMP, OperationPlan, PlanItem, PlanStep, make_plan
from .sysops import REAL, Stat

EXIT = {"complete": 0, "refused": 2, "rolled_back": 3, "stopped": 4, "interrupted": 4, "rollback_incomplete": 4,
        "blocked": 5}
PHASE_OF_KIND = {"rename": "forward", "rollback": "rollback", "undo": "undo", "finish": "finish"}
_REV_KIND = {DIRECT: DIRECT, TO_TEMP: FROM_TEMP, FROM_TEMP: TO_TEMP}
# Phases that move names away from where the user had them. Putting names back (unwind,
# rollback) goes on even if the journal vanished: stopping there would leave temp names behind.
_AWAY_PHASES = ("forward", "undo", "finish")


@dataclass
class ItemResult:
    status: str          # RENAMED | NOT_ATTEMPTED | FAILED | ROLLED_BACK | LEFT_AT | UNRECOGNISED_AT | UNKNOWN
    at: bytes | None     # the item's name in its directory now, when known
    errno: int | None = None
    text: str = ""


@dataclass
class Failure:
    step: PlanStep | None
    errno: int | None
    text: str
    phase: str = "forward"
    unrecognised_at: bytes | None = None   # a name now holding something that is not ours
    lost_item: int | None = None           # item whose whereabouts are unknown
    retryable: bool = True                 # False once the rename took effect or a name check failed


class StepFailure(Exception):
    def __init__(self, f: Failure):
        super().__init__(f.text)
        self.f = f


@dataclass
class RunReport:
    batch_id: str
    state: str
    items: dict[int, ItemResult] = field(default_factory=dict)
    journal_path: bytes | None = None
    refused: list[tuple[int | None, str]] = field(default_factory=list)
    failure: Failure | None = None
    unwind_failed: bool = False
    rollback_batch_id: str | None = None
    rollback_journal_path: bytes | None = None
    unrecognised: list[tuple[bytes, bytes]] = field(default_factory=list)   # (directory path, name)
    journal_unfinished: bool = False     # the final state record could not be written; recovery checks it
    journal_lost: bool = False           # the journal file was deleted, moved or replaced during the run

    @property
    def exit_code(self) -> int:
        return EXIT[self.state]


@dataclass
class ExecOptions:
    ops: object = REAL
    on_error: str = "rollback"                                 # rollback | stop
    decide: Callable[[Failure], str] | None = None             # control channel: retry | rollback | stop
    cancel: Callable[[], bool] | None = None
    volume_check: Callable[[int, Volume], str | None] | None = None
    take_lock: bool = True
    handle_signals: bool = False
    max_retries: int = 3
    refuse_if_unresolved: bool = False   # CLI/GUI: no new batch while an interrupted one is unresolved (§5.10.8)
    on_started: Callable[[bytes], None] | None = None    # the journal's plan section is durable (path)
    progress: Callable[[int, int], None] | None = None   # forward steps done, total


# --- identity ---------------------------------------------------------------------------------


def _kind_of(st: Stat) -> Kind:
    if st.is_symlink:
        return Kind.SYMLINK
    if st.is_dir:
        return Kind.DIR
    if st.is_reg:
        return Kind.FILE
    return Kind.OTHER


def identity_ok(ops, fd: int, name: bytes, st: Stat | None, it: PlanItem, weak: bool) -> bool:
    """PLAN §5.6 identity table. Directories are never compared by size or mtime."""
    if st is None or _kind_of(st) is not it.kind:
        return False
    if not weak and (st.dev != it.dev or st.ino != it.ino):
        return False
    if it.kind is Kind.FILE:
        return st.size == it.size and st.mtime_ns == it.mtime_ns
    if it.kind is Kind.SYMLINK:
        try:
            return ops.readlinkat(fd, name) == it.link_target
        except OSError:
            return False
    return True


def real_volume_check() -> Callable[[int, Volume], str | None]:
    info = FsInfo()

    def check(fd: int, planned: Volume) -> str | None:
        try:
            v = info.volume_for_fd(fd)
        except OSError as e:
            return f"cannot identify the drive: {e}"
        if not v.allowlisted:
            return v.refusal or "filesystem not supported"
        if v.fstype != planned.fstype:
            return f"the drive changed ({planned.fstype} -> {v.fstype})"
        if planned.uuid is not None and v.uuid != planned.uuid:
            return "a different drive is mounted at this place now"
        if v.read_only:
            return "the drive is now mounted read-only"
        return None
    return check


# --- the runner --------------------------------------------------------------------------------


class _Runner:
    def __init__(self, plan: OperationPlan, journal: Journal, opts: ExecOptions, phase: str,
                 cur: dict[int, bytes] | None = None):
        self.plan = plan
        self.j = journal
        self.ops = opts.ops
        self.opts = opts
        self.phase = phase
        self.items = {it.i: it for it in plan.items}
        self.dirs = {d.d: d for d in plan.dirs}
        self.vols = {v.mnt_id: v for v in plan.volumes}
        self.cur = dict(cur) if cur is not None else {it.i: it.old for it in plan.items}
        self.n = 0
        self._fd: int | None = None
        self._fd_dir: int | None = None
        self.excluded: set[int] = set()          # items we lost track of (never moved again)
        self._dirty: set[int] = set()            # folders with renames not yet fsynced
        self.unrecognised: list[tuple[bytes, bytes]] = []

    def weak(self, d: int) -> bool:
        return self.vols[self.dirs[d].mnt_id].identity.value == "WEAK"

    def dir_fd(self, d: int) -> int:
        if self._fd_dir == d:
            return self._fd
        self.close()
        pd = self.dirs[d]
        try:
            fd = self.ops.open_dir(pd.path)
        except OSError as e:
            raise StepFailure(Failure(None, e.errno, f"cannot open folder {os.fsdecode(pd.path)}: {e.strerror}",
                                      self.phase))
        try:
            st = self.ops.statx(fd, b"")
        except OSError as e:
            self.ops.close(fd)
            raise StepFailure(Failure(None, e.errno, f"cannot check folder {os.fsdecode(pd.path)}: {e.strerror}",
                                      self.phase))
        if not st.is_dir or (not self.weak(d) and (st.dev, st.ino) != (pd.dev, pd.ino)):
            self.ops.close(fd)
            raise StepFailure(Failure(None, None, f"folder {os.fsdecode(pd.path)} is not the one that was planned",
                                      self.phase))
        self._fd, self._fd_dir = fd, d
        return fd

    @property
    def unsynced(self) -> bool:
        """Some rename is not known to be durable (PLAN §5.10: fsync every touched folder before
        the final state). Each folder is synced when the runner leaves it, while it can still be
        opened: a folder whose parent is renamed later cannot be reopened at its planned path."""
        return bool(self._dirty)

    def close(self) -> None:
        if self._fd is not None:
            try:
                if self._fd_dir in self._dirty:
                    self.ops.fsync_dir(self._fd)
                    self._dirty.discard(self._fd_dir)
            except OSError:
                pass                    # stays dirty: no final state will be written
            finally:
                try:
                    self.ops.close(self._fd)
                finally:
                    self._fd = self._fd_dir = None

    def do(self, s: PlanStep, rev: bool) -> None:
        it = self.items[s.i]
        if s.i in self.excluded:
            raise StepFailure(Failure(s, None, "this item was not positively identified earlier; not moved", self.phase))
        frm = self.cur[s.i]
        to = s.from_ if rev else s.to
        expected_from = s.to if rev else s.from_
        if frm != expected_from and not rev:
            raise StepFailure(Failure(s, None, "internal: item is not where the plan expects it", self.phase))
        fd = self.dir_fd(s.d)
        weak = self.weak(s.d)
        st = self.ops.statx_or_none(fd, frm)
        if not identity_ok(self.ops, fd, frm, st, it, weak):
            raise StepFailure(Failure(s, None, f"{os.fsdecode(frm)!r} changed or disappeared since the preview",
                                      self.phase))
        if self.phase in _AWAY_PHASES and not self.j.on_disk():
            raise StepFailure(Failure(s, None, "the journal file was deleted, moved or replaced; "
                                               "the rename was not attempted", self.phase, retryable=False))
        self.n += 1
        n = self.n
        try:
            faults.point("before_op_write", n, self.phase)
            self.j.op(n, s.s, rev, s.strict)
            faults.point("after_op_write", n, self.phase)
            if s.strict:
                faults.point("after_op_sync", n, self.phase)
        except OSError as e:
            raise StepFailure(Failure(s, e.errno, f"the journal could not be written ({e.strerror}); "
                                                  "the rename was not attempted", self.phase))
        try:
            faults.point("before_rename", n, self.phase)
            self.ops.rename_noreplace(fd, frm, to)
        except OSError as e:
            self._record_fail(n, e.errno, e.strerror or str(e))
            hint = " (nothing was overwritten)" if e.errno == 17 else ""
            raise StepFailure(Failure(s, e.errno, f"renaming {os.fsdecode(frm)!r} to {os.fsdecode(to)!r} failed: "
                                                  f"{e.strerror}{hint}", self.phase))
        self.cur[s.i] = to
        self._dirty.add(s.d)
        try:
            faults.point("after_rename", n, self.phase)
            st2 = self.ops.statx_or_none(fd, to)
        except OSError as e:
            raise StepFailure(Failure(s, e.errno, f"checking the renamed item failed: {e.strerror}", self.phase))
        if not identity_ok(self.ops, fd, to, st2, it, weak):
            self.excluded.add(s.i)
            if st2 is not None:
                self.unrecognised.append((self.dirs[s.d].path, to))
            self._note("unrecognised", n, to)
            raise StepFailure(Failure(s, None, f"after renaming, {os.fsdecode(to)!r} is not the expected item; "
                                               "it is left where it is", self.phase,
                                      unrecognised_at=to if st2 is not None else None, lost_item=s.i))
        if not weak:
            st_old = self.ops.statx_or_none(fd, frm)
            if st_old is not None and (st_old.dev, st_old.ino) == (it.dev, it.ino) and \
                    name_key(frm, self.dirs[s.d].key_rule) != name_key(to, self.dirs[s.d].key_rule):
                raise StepFailure(Failure(s, None, f"{os.fsdecode(frm)!r} still refers to the item after renaming",
                                          self.phase))
        try:
            faults.point("after_verify", n, self.phase)
            if s.strict:
                self.ops.fsync_dir(fd)
                faults.point("after_dir_fsync", n, self.phase)
            self.j.ok(n, s.strict)
            faults.point("after_ok", n, self.phase)
        except OSError as e:
            raise StepFailure(Failure(s, e.errno, f"could not record the finished rename ({e.strerror})",
                                      self.phase))

    def _record_fail(self, n: int, errno: int | None, text: str) -> None:
        try:
            self.j.fail(n, errno, text)
        except OSError:
            pass  # the failure itself is reported; recovery resolves the op by inspection

    def _note(self, what: str, n: int, name: bytes) -> None:
        try:
            self.j.note(what, n=n, name=name)
        except OSError:
            pass

    def verify_group(self, d: int, steps: list[PlanStep]) -> None:
        """Every final name in this directory must be present byte-exactly (PLAN §5.7)."""
        fd = self.dir_fd(d)
        try:
            names = {n for n, _ in self.ops.list_dir(fd)}
        except OSError as e:
            raise StepFailure(Failure(None, e.errno, f"cannot list {os.fsdecode(self.dirs[d].path)} to check the "
                                                     f"new names: {e.strerror}", self.phase, retryable=False))
        for s in steps:
            it = self.items[s.i]
            if self.cur.get(s.i) == it.new and it.new not in names:
                actual = self._find_actual(fd, it, names)
                if actual is not None:
                    self.cur[s.i] = actual
                raise StepFailure(Failure(s, None, f"the filesystem stored {os.fsdecode(it.new)!r} as "
                                                   f"{os.fsdecode(actual or b'?')!r}", self.phase))
        try:
            self.ops.fsync_dir(fd)
        except OSError as e:
            raise StepFailure(Failure(None, e.errno, f"making the renames in {os.fsdecode(self.dirs[d].path)} "
                                                     f"durable failed: {e.strerror}", self.phase, retryable=False))
        self._dirty.discard(d)

    def _find_actual(self, fd: int, it: PlanItem, names: set[bytes]) -> bytes | None:
        """The name the filesystem stored instead of ``it.new``, found by identity. Never guessed
        for a hard-linked file: another name of the same inode may be an untouched entry (I8)."""
        if it.nlink > 1:
            return None
        others = {c for k, c in self.cur.items() if k != it.i}
        for n in names:
            if n in others:
                continue
            st = self.ops.statx_or_none(fd, n)
            if st is not None and (st.dev, st.ino) == (it.dev, it.ino):
                return n
        return None


# --- pre-flight (PLAN §5.6 step 1) --------------------------------------------------------------


def preflight(plan: OperationPlan, opts: ExecOptions) -> list[tuple[int | None, str]]:
    ops = opts.ops
    reasons: list[tuple[int | None, str]] = []
    vols = {v.mnt_id: v for v in plan.volumes}
    vcheck = opts.volume_check
    if vcheck is None and ops is REAL:
        vcheck = real_volume_check()
    items_by_dir: dict[int, list[PlanItem]] = {}
    for it in plan.items:
        items_by_dir.setdefault(it.d, []).append(it)
    steps_by_dir: dict[int, list[PlanStep]] = {}
    for s in plan.steps:
        steps_by_dir.setdefault(s.d, []).append(s)
    for d in plan.dirs:
        try:
            fd = ops.open_dir(d.path)
        except OSError as e:
            reasons.append((None, f"{os.fsdecode(d.path)}: cannot open ({e.strerror})"))
            continue
        try:
            vol = vols[d.mnt_id]
            weak = vol.identity.value == "WEAK"
            st = ops.statx(fd, b"")
            if not st.is_dir or (not weak and (st.dev, st.ino) != (d.dev, d.ino)):
                reasons.append((None, f"{os.fsdecode(d.path)}: this is no longer the folder that was scanned"))
                continue
            if vcheck is not None:
                why = vcheck(fd, vol)
                if why:
                    reasons.append((None, f"{os.fsdecode(d.path)}: {why}"))
                    continue
            listing = [n for n, _ in ops.list_dir(fd)]
            if plan.uses_dir_count and len(listing) != d.entry_count:
                reasons.append((None, f"{os.fsdecode(d.path)}: the number of items changed "
                                      f"({d.entry_count} -> {len(listing)}) and the names use it"))
            moving = {s.i for s in steps_by_dir.get(d.d, [])}
            olds = {it.old for it in items_by_dir.get(d.d, []) if it.i in moving}
            for it in items_by_dir.get(d.d, []):
                s = ops.statx_or_none(fd, it.old)
                if s is None:
                    reasons.append((it.i, f"{os.fsdecode(it.old)!r} no longer exists"))
                elif not identity_ok(ops, fd, it.old, s, it, weak):
                    reasons.append((it.i, f"{os.fsdecode(it.old)!r} changed since the preview"))
            key = lambda b: name_key(b, d.key_rule)  # noqa: E731
            held = {}
            for n in listing:
                held.setdefault(key(n), []).append(n)
            by_i = {it.i: it for it in items_by_dir.get(d.d, [])}
            for s in steps_by_dir.get(d.d, []):
                it = by_i[s.i]
                peers = it.new_peers if s.to == it.new else ()
                holders = [n for n in held.get(key(s.to), []) if n not in olds and n not in peers]
                if s.kind == TO_TEMP and held.get(key(s.to)):
                    reasons.append((s.i, f"the temporary name {os.fsdecode(s.to)!r} is in use"))
                elif holders:
                    reasons.append((s.i, f"{os.fsdecode(holders[0])!r} now exists and takes the new name"))
        finally:
            ops.close(fd)
    return reasons


# --- the public entry point --------------------------------------------------------------------


class _SignalFlag:
    def __init__(self):
        self.hit: int | None = None
        self.prev = {}

    def install(self):
        if threading.current_thread() is not threading.main_thread():
            return
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            self.prev[sig] = signal.signal(sig, self._on)

    def _on(self, signum, frame):
        self.hit = signum

    def restore(self):
        for sig, h in self.prev.items():
            signal.signal(sig, h)


def execute(plan: OperationPlan, opts: ExecOptions | None = None) -> RunReport:
    opts = opts or ExecOptions()
    if opts.take_lock:
        with exec_lock():
            return _execute(plan, opts)
    return _execute(plan, opts)


def _execute(plan: OperationPlan, opts: ExecOptions) -> RunReport:
    rep = RunReport(plan.batch_id, "refused")
    if opts.refuse_if_unresolved:
        from .recovery import unresolved_families   # late import: recovery builds on this module
        blocking = unresolved_families(include_set_aside=False)
        if blocking:
            rep.state = "blocked"
            rep.refused = [(None, "an interrupted batch must be resolved or set aside first: "
                                  + ", ".join(f.root.batch_id for f in blocking))]
            for it in plan.items:
                rep.items[it.i] = ItemResult("NOT_ATTEMPTED", it.old)
            return rep
    reasons = preflight(plan, opts)
    if reasons:
        rep.refused = reasons
        for it in plan.items:
            rep.items[it.i] = ItemResult("NOT_ATTEMPTED", it.old)
        return rep
    try:
        j = Journal.create(plan)
    except OSError as e:
        _discard_unstarted(plan.batch_id, e)
        rep.refused = [(None, f"the journal could not be created: {e.strerror or e}")]
        for it in plan.items:
            rep.items[it.i] = ItemResult("NOT_ATTEMPTED", it.old)
        return rep
    rep.journal_path = j.path
    if opts.on_started is not None:
        try:
            opts.on_started(j.path)
        except Exception:      # a reporting hook never decides anything about the batch
            pass
    sig = _SignalFlag()
    if opts.handle_signals:
        sig.install()
    try:
        return _run(plan, j, opts, rep, sig)
    finally:
        sig.restore()
        j.close()


def _cancelled(opts: ExecOptions, sig: _SignalFlag) -> bool:
    return sig.hit is not None or bool(opts.cancel and opts.cancel())


def _run(plan: OperationPlan, j: Journal, opts: ExecOptions, rep: RunReport, sig: _SignalFlag) -> RunReport:
    base_phase = PHASE_OF_KIND.get(plan.kind, "forward")
    r = _Runner(plan, j, opts, base_phase)
    steps = list(plan.steps)
    done: list[PlanStep] = []
    failed_item: dict[int, Failure] = {}
    retries = 0
    i = 0
    cancelled = False
    try:
        while True:
            failure = None
            never_retry = False
            cycle_start: int | None = None      # index into `done` where the open cycle began
            cycle_plan_index: int | None = None
            group: list[PlanStep] = []
            while i < len(steps):
                if _cancelled(opts, sig):
                    cancelled = True
                    failure = Failure(None, None, "stopped on request", base_phase)
                    break
                s = steps[i]
                if s.kind == TO_TEMP:
                    cycle_start, cycle_plan_index = len(done), i
                try:
                    r.do(s, False)
                except StepFailure as e:
                    failure = e.f
                    never_retry = not e.f.retryable     # the cause itself cannot go away
                    if r.cur.get(s.i) != s.from_:
                        failure = replace(failure, retryable=False)   # it moved: repeating the step is wrong
                    if r.cur.get(s.i) == s.to and s.i not in r.excluded:
                        done.append(s)      # the rename itself happened; a later check failed
                    break
                done.append(s)
                group.append(s)
                if s.kind == FROM_TEMP:
                    cycle_start = cycle_plan_index = None
                i += 1
                if opts.progress is not None:
                    try:
                        opts.progress(i, len(steps))
                    except Exception:
                        pass
                if i == len(steps) or steps[i].d != s.d:
                    try:
                        r.verify_group(s.d, group)
                    except StepFailure as e:
                        failure = replace(e.f, retryable=False)   # a retry would skip this check
                        break
                    group = []
            if failure is None:
                r.close()
                rep.state = "complete"
                rep.items = {it.i: ItemResult("RENAMED" if it.old != it.new else "UNCHANGED", r.cur[it.i])
                             for it in plan.items}
                _final(j, "complete", rep, (r,))
                return rep

            rep.failure = failure
            if failure.step is not None:
                failed_item[failure.step.i] = failure
            # 1. unwind the open cycle, in reverse order
            if cycle_start is not None:
                for s in reversed(done[cycle_start:]):
                    r.phase = "unwind"
                    try:
                        r.do(s, True)
                    except StepFailure as e:
                        if r.cur.get(s.i) == s.from_:
                            done.pop()      # the reverse move happened; a later check failed
                        rep.unwind_failed = True
                        rep.failure = Failure(failure.step, failure.errno,
                                              failure.text + f"; then undoing the unfinished swap failed: {e.f.text}",
                                              failure.phase, failure.unrecognised_at, failure.lost_item)
                        break
                    done.pop()
                else:
                    if failure.step is not None and r.cur.get(failure.step.i) == failure.step.from_ \
                            and not never_retry:
                        failure = replace(failure, retryable=True)   # back at the cycle start: clean
                        rep.failure = failure
                r.phase = base_phase
            # 2. policy or decision (a signal never starts a long rollback: PLAN §5.11)
            if sig.hit is not None:
                decision = "stop"
            elif opts.decide is not None and not rep.unwind_failed:
                try:
                    decision = opts.decide(rep.failure)
                except (OSError, EOFError):
                    decision = "rollback"    # control channel lost: the safe default
            else:
                decision = opts.on_error
            if decision == "retry" and retries < opts.max_retries and not rep.unwind_failed \
                    and failure.lost_item is None and not cancelled and rep.failure.retryable:
                retries += 1
                if cycle_plan_index is not None:
                    i = cycle_plan_index
                continue
            break

        r.close()
        rep.unrecognised = list(r.unrecognised)
        if decision == "rollback" and done:
            return _rollback(plan, j, opts, rep, r, done, failed_item)
        if decision == "retry":
            decision = "stop"          # retries exhausted or not allowed
        state = "interrupted" if sig.hit is not None else "stopped"
        if decision == "rollback" and not done:
            # nothing of ours was left renamed; a stranger we moved and could not identify
            # afterwards means the disk is not what it was
            state = "rollback_incomplete" if r.excluded else "rolled_back"
        if rep.unwind_failed:
            state = "rollback_incomplete"
        _finish_items(plan, rep, r.cur, done, failed_item, r.excluded,
                      mode="rollback" if state != "stopped" and state != "interrupted" else "stop")
        rep.state = state
        _final(j, state, rep, (r,))
        return rep
    finally:
        r.close()


def _rollback(plan, j, opts, rep, r: _Runner, done: list[PlanStep], failed_item) -> RunReport:
    """Reverse the completed steps, in reverse order, as a new journaled batch (I5)."""
    rb_id = str(uuid.uuid4())
    rsteps = []
    seen: set[int] = set()
    for s in reversed(done):
        if s.i in r.excluded:
            continue
        frm = r.cur[s.i] if s.i not in seen else s.to   # the newest step may have an altered name
        seen.add(s.i)
        rsteps.append(PlanStep(len(rsteps) + 1, s.i, s.d, frm, s.from_, _REV_KIND[s.kind], s.strict))
    # Each item's "old" in the rollback journal is where it was when the rollback started, so
    # that every journal is self-contained for recovery (start positions + its own op log).
    rb = make_plan(rb_id, "rollback", plan.batch_id, None, plan.volumes, plan.dirs,
                   [PlanItem(it.i, it.d, r.cur[it.i], it.old, it.kind, it.dev, it.ino, it.size, it.mtime_ns,
                             it.nlink, it.link_target, it.entry_id,
                             it.new_peers if r.cur[it.i] == it.new else (), it.old_peers)
                    for it in plan.items], rsteps, False)
    rep.rollback_batch_id = rb_id
    try:
        jr = Journal.create(rb)
    except OSError as e:
        _discard_unstarted(rb_id, e)     # frees the space the final state record may need
        rep.failure = Failure(None, e.errno, (rep.failure.text if rep.failure else "") +
                              f"; rolling back was not possible: the journal could not be created ({e.strerror})")
        _finish_items(plan, rep, r.cur, done, failed_item, r.excluded, mode="rollback")
        rep.state = "rollback_incomplete"
        _final(j, "rollback_incomplete", rep, (r,))
        return rep
    rep.rollback_journal_path = jr.path
    rr = _Runner(rb, jr, opts, "rollback", cur=r.cur)
    rr.excluded = set(r.excluded)
    ok_all = True
    try:
        for s in rsteps:
            try:
                rr.do(s, False)
            except StepFailure as e:
                ok_all = False
                rep.failure = Failure(rep.failure.step if rep.failure else None,
                                      rep.failure.errno if rep.failure else None,
                                      (rep.failure.text if rep.failure else "") + f"; rolling back stopped: {e.f.text}",
                                      "rollback")
                break
        state = "rolled_back" if ok_all and not rr.excluded else "rollback_incomplete"
        rep.unrecognised += [u for u in rr.unrecognised if u not in rep.unrecognised]
        _finish_items(plan, rep, rr.cur, done, failed_item, rr.excluded, mode="rollback")
        rep.state = state
        if _final(jr, "complete" if ok_all else "stopped", rep, (r, rr)):
            _final(j, state, rep)
        return rep
    finally:
        rr.close()
        jr.close()


def _finish_items(plan, rep: RunReport, cur, done, failed_item, excluded, mode: str) -> None:
    """Where each item is now. mode: "stop" (renamed items count as RENAMED) or "rollback"."""
    touched = {s.i for s in done}
    for it in plan.items:
        at = cur.get(it.i)
        f = failed_item.get(it.i)
        if it.i in excluded:
            rep.items[it.i] = ItemResult("UNKNOWN", None, None, "lost track of this item after a failed check; "
                                                               "see the unrecognised list")
        elif it.old == it.new and at == it.old:
            rep.items[it.i] = ItemResult("UNCHANGED", at)
        elif at == it.new:
            rep.items[it.i] = ItemResult("RENAMED" if mode == "stop" else "LEFT_AT", at)
        elif at == it.old:
            if f is not None:
                rep.items[it.i] = ItemResult("FAILED", at, f.errno, f.text)
            elif it.i in touched:
                rep.items[it.i] = ItemResult("ROLLED_BACK", at)
            else:
                rep.items[it.i] = ItemResult("NOT_ATTEMPTED", at)
        else:
            rep.items[it.i] = ItemResult("LEFT_AT", at, None if f is None else f.errno, "" if f is None else f.text)


def _discard_unstarted(batch_id: str, e: OSError) -> None:
    """A journal whose creation failed holds no run: remove it so it does not keep the disk full.
    Never when it already existed (that is an earlier run of the same plan)."""
    if e.errno == _errno.EEXIST:
        return
    from .history import discard_unstarted    # history imports this module
    try:
        discard_unstarted(batch_id)
    except OSError:
        pass


def _final(j: Journal, state: str, rep: RunReport, runners: tuple = ()) -> bool:
    """Write the final state record, once every rename of ``runners`` is durable. If a folder
    sync or the write fails, no final state is written: recovery re-checks the disk."""
    for rn in runners:
        rn.close()
    if not j.on_disk():
        rep.journal_lost = True     # undo and recovery cannot find this batch: say so
    if any(rn.unsynced for rn in runners):
        rep.journal_unfinished = True
        return False
    try:
        j.state(state, _counts(rep))
        return True
    except OSError:
        rep.journal_unfinished = True
        return False


def _counts(rep: RunReport) -> dict[str, int]:
    c: dict[str, int] = {}
    for res in rep.items.values():
        c[res.status] = c.get(res.status, 0) + 1
    return c

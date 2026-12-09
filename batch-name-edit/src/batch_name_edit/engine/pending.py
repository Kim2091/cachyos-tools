"""Pending plan files (PLAN §3.3): how the GUI hands a plan to ``batch-name-edit-cli exec --plan``.

``$XDG_STATE_HOME/batch-name-edit/pending/<batch_id>.plan``, directory 0700, file 0600. Same
line format as a journal's plan section (CRC per line, ``plan_end`` with the SHA-256 of the
lines above). ``exec`` rebuilds the plan, recomputes its hash and refuses any mismatch, then
deletes the file once the journal's plan section is durable.
"""

from __future__ import annotations

import hashlib
import os

from . import journal as J
from .locks import ensure_state_dir
from .model import CaseRule, IdentityStrength, Kind, NameRules, Volume
from .planner import OperationPlan, PlanDir, PlanItem, PlanStep, make_plan

MAX_PLAN_BYTES = 512 * 1024 * 1024


class PlanFileError(ValueError):
    pass


def pending_dir() -> bytes:
    d = os.path.join(ensure_state_dir(), b"pending")
    os.makedirs(d, mode=0o700, exist_ok=True)
    if not d.endswith(b"/batch-name-edit/pending"):
        raise AssertionError("pending directory escaped the app state directory")
    return d


def _path_for(batch_id: str) -> bytes:
    if not batch_id or not all(c in "0123456789abcdef-" for c in batch_id):
        raise PlanFileError("bad batch id")
    return os.path.join(pending_dir(), batch_id.encode() + b".plan")


def write_plan(plan: OperationPlan) -> bytes:
    path = _path_for(plan.batch_id)
    h = hashlib.sha256()
    lines = [J.encode_line(r) for r in J.plan_records(plan)]
    for ln in lines:
        h.update(ln)
    lines.append(J.encode_line({"t": "plan_end", "volumes": len(plan.volumes), "dirs": len(plan.dirs),
                                "items": len(plan.items), "steps": len(plan.steps), "sha256": h.hexdigest()}))
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        data = memoryview(b"".join(lines))
        while data:
            n = os.write(fd, data)
            data = data[n:]
        os.fsync(fd)
    finally:
        os.close(fd)
    return path


def _check_location(path: bytes) -> None:
    d = pending_dir()
    if os.path.dirname(os.path.abspath(path)) != d or not os.path.basename(path).endswith(b".plan"):
        raise PlanFileError("a plan file must be in the app's pending directory")


def read_plan(path: bytes) -> OperationPlan:
    """Parse and verify a plan file. Every inconsistency is refused."""
    _check_location(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        st = os.fstat(fd)
        if st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise PlanFileError("the plan file has the wrong owner or permissions")
        chunks, total = [], 0
        while True:
            b = os.read(fd, 1 << 20)
            if not b:
                break
            total += len(b)
            if total > MAX_PLAN_BYTES:
                raise PlanFileError("the plan file is too large")
            chunks.append(b)
    finally:
        os.close(fd)
    raw = b"".join(chunks)
    if not raw.endswith(b"\n"):
        raise PlanFileError("the plan file is incomplete")
    h = hashlib.sha256()
    recs = []
    end = None
    for ln in raw[:-1].split(b"\n"):
        try:
            rec = J.decode_line(ln)
        except (ValueError, UnicodeDecodeError):
            raise PlanFileError("the plan file is damaged") from None
        if end is not None:
            raise PlanFileError("data after the end of the plan")
        if rec.get("t") == "plan_end":
            end = rec
            continue
        h.update(ln + b"\n")
        recs.append(rec)
    if end is None or end.get("sha256") != h.hexdigest():
        raise PlanFileError("the plan file is incomplete or damaged")
    plan = plan_from_records(recs)
    if os.path.basename(path) != plan.batch_id.encode() + b".plan":
        raise PlanFileError("the plan file name does not match its batch")
    if (end.get("volumes"), end.get("dirs"), end.get("items"), end.get("steps")) != \
            (len(plan.volumes), len(plan.dirs), len(plan.items), len(plan.steps)):
        raise PlanFileError("the plan file counts do not match")
    return plan


def _check_name(n) -> None:
    """One path component: every rename is relative to its folder's descriptor."""
    if not isinstance(n, bytes) or n in (b"", b".", b"..") or b"/" in n or b"\0" in n:
        raise PlanFileError(f"the plan contains an invalid name {n!r}")


def plan_from_records(recs: list[dict]) -> OperationPlan:
    """Rebuild an OperationPlan from plan-section records and verify its hash."""
    hdr = [r for r in recs if r.get("t") == "header"]
    if len(hdr) != 1 or hdr[0].get("format") != J.FORMAT:
        raise PlanFileError("not a plan of a known format")
    h = hdr[0]
    vols, dirs, items, steps = [], [], [], []
    try:
        for r in recs:
            t = r.get("t")
            if t == "volume":
                vols.append(Volume(r["v"], r["fstype"], J.get(r, "mountpoint") or b"", "", r.get("uuid"),
                                   r.get("fsid") or 0, True, None, IdentityStrength(r["identity"]),
                                   NameRules(r["name_rules"]), bool(r.get("journaled_fs")), False))
            elif t == "dir":
                dirs.append(PlanDir(r["d"], J.get(r, "path"), r["v"], r["dev"], r["ino"], CaseRule(r["case_rule"]),
                                    CaseRule(r["key_rule"]), r["name_rules"], r["entry_count"]))
            elif t == "item":
                import base64
                op = tuple(base64.b64decode(x, validate=True) for x in r.get("old_peers_b64", ()))
                np_ = tuple(base64.b64decode(x, validate=True) for x in r.get("new_peers_b64", ()))
                items.append(PlanItem(r["i"], r["d"], J.get(r, "old"), J.get(r, "new"), Kind(r["kind"]), r["dev"],
                                      r["ino"], r["size"], r["mtime_ns"], r["nlink"], J.get(r, "link_target"), -1,
                                      op, np_))
            elif t == "step":
                steps.append(PlanStep(r["s"], r["i"], r["d"], J.get(r, "from"), J.get(r, "to"), r["kind"],
                                      bool(r["strict"])))
            elif t != "header":
                raise PlanFileError(f"unexpected record {t!r} in a plan")
    except (KeyError, TypeError, ValueError) as e:
        raise PlanFileError(f"the plan file is malformed: {e}") from None
    for it in items:
        for n in (it.old, it.new) + tuple(it.old_peers) + tuple(it.new_peers):
            _check_name(n)
    for st in steps:
        _check_name(st.from_)
        _check_name(st.to)
    plan = make_plan(h["batch_id"], h["kind"], h.get("parent_batch"), h.get("preview_id"), vols, dirs, items, steps,
                     bool(h.get("uses_dir_count")))
    if plan.plan_hash != h.get("plan_hash"):
        raise PlanFileError("the plan does not match its hash")
    return plan


def discard(path: bytes) -> None:
    """Delete a pending plan file (after its journal's plan section is durable)."""
    _check_location(path)
    try:
        os.unlink(path)     # structural rule: only pending.py and history.py may unlink, each its own files
    except FileNotFoundError:
        pass


__all__ = ["PlanFileError", "discard", "pending_dir", "plan_from_records", "read_plan", "write_plan"]

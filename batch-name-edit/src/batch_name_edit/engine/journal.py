"""Write-ahead journal (PLAN §5.10; format in docs/journal-format.md).

JSON Lines, one CRC32 per line. The plan section (header .. plan_end) is fsynced, together with
the journal directory, before step 1. Then every physical rename is one ``op`` record written
before the rename; strict ops are fdatasync'ed before the rename. If a record cannot be written
or synced, the caller must not rename (JournalError).
"""

from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import os
import socket
import time
import zlib
from dataclasses import dataclass, field
from typing import Any

from .. import __version__ as APP_VERSION     # recorded in every journal header
from . import faults, sysops
from .locks import ensure_state_dir

FORMAT = 1
SYNC_EVERY_OPS = 256
SYNC_EVERY_S = 1.0
RESERVE_PER_STEP = 2 * 2 * 96     # op + ok, forwards and possibly reversed, ~96 bytes each


# Bytes of each journal known to be on stable storage (test seam for the power-cut simulation:
# a test may cut a journal back to this length after FakeFS.crash()).
DURABLE: dict[bytes, int] = {}


# Record types of the plan section (before plan_end). Anything else records a run.
PLAN_RECORD_TYPES = frozenset({"header", "volume", "dir", "item", "step"})


class JournalError(OSError):
    """A record could not be made durable; no rename may follow."""


def put(rec: dict, key: str, value: bytes | None) -> None:
    if value is None:
        rec[key] = None
        return
    try:
        rec[key] = value.decode("utf-8")
    except UnicodeDecodeError:
        rec[key + "_b64"] = base64.b64encode(value).decode("ascii")


def get(rec: dict, key: str) -> bytes | None:
    if key + "_b64" in rec:
        return base64.b64decode(rec[key + "_b64"], validate=True)
    v = rec.get(key)
    return None if v is None else v.encode("utf-8")


def encode_line(rec: dict) -> bytes:
    body = json.dumps(rec, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    crc = zlib.crc32(body.encode("utf-8"))
    return (body[:-1] + f',"crc":{crc}}}\n').encode("utf-8")


def decode_line(raw: bytes) -> dict:
    obj = json.loads(raw.decode("utf-8"))
    if not isinstance(obj, dict) or "crc" not in obj:
        raise ValueError("no crc")
    crc = obj.pop("crc")
    body = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if zlib.crc32(body.encode("utf-8")) != crc:
        raise ValueError("crc mismatch")
    return obj


def journal_dir() -> bytes:
    d = os.path.join(ensure_state_dir(), b"journal")
    os.makedirs(d, mode=0o700, exist_ok=True)
    if not d.endswith(b"/batch-name-edit/journal"):
        raise AssertionError("journal directory escaped the app state directory")
    return d


def journal_path(batch_id: str) -> bytes:
    if not all(c in "0123456789abcdef-" for c in batch_id) or not batch_id:
        raise ValueError("bad batch id")
    return os.path.join(journal_dir(), batch_id.encode() + b".jsonl")


def plan_records(plan, created_utc: float | None = None) -> list[dict]:
    recs: list[dict] = [{
        "t": "header", "format": FORMAT, "app_version": APP_VERSION, "batch_id": plan.batch_id,
        "kind": plan.kind, "parent_batch": plan.parent_batch, "preview_id": plan.preview_id,
        "created_utc": time.time() if created_utc is None else created_utc,
        "host": socket.gethostname(), "uid": os.getuid(), "plan_hash": plan.plan_hash,
        "uses_dir_count": plan.uses_dir_count,
    }]
    for v in plan.volumes:
        r = {"t": "volume", "v": v.mnt_id, "fstype": v.fstype, "uuid": v.uuid, "fsid": v.fsid,
             "identity": v.identity.value, "journaled_fs": v.journaled, "name_rules": v.name_rules.value}
        put(r, "mountpoint", v.mountpoint)
        recs.append(r)
    for d in plan.dirs:
        r = {"t": "dir", "d": d.d, "v": d.mnt_id, "dev": d.dev, "ino": d.ino, "case_rule": d.case_rule.value,
             "key_rule": d.key_rule.value, "name_rules": d.name_rules, "entry_count": d.entry_count}
        put(r, "path", d.path)
        recs.append(r)
    for it in plan.items:
        r = {"t": "item", "i": it.i, "d": it.d, "kind": it.kind.value, "dev": it.dev, "ino": it.ino,
             "size": it.size, "mtime_ns": it.mtime_ns, "nlink": it.nlink}
        put(r, "old", it.old)
        put(r, "new", it.new)
        put(r, "link_target", it.link_target)
        if it.old_peers:
            r["old_peers_b64"] = [base64.b64encode(x).decode("ascii") for x in it.old_peers]
        if it.new_peers:
            r["new_peers_b64"] = [base64.b64encode(x).decode("ascii") for x in it.new_peers]
        recs.append(r)
    for s in plan.steps:
        r = {"t": "step", "s": s.s, "i": s.i, "d": s.d, "kind": s.kind, "strict": s.strict}
        put(r, "from", s.from_)
        put(r, "to", s.to)
        recs.append(r)
    return recs


class Journal:
    def __init__(self, path: bytes, fd: int):
        self.path = path
        self.fd = fd
        self._unsynced = 0
        self._last_sync = time.monotonic()
        self.closed = False
        self.writes = 0
        self.size = 0

    @classmethod
    def create(cls, plan) -> "Journal":
        path = journal_path(plan.batch_id)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)   # held for the journal's lifetime (§5.13)
        j = cls(path, fd)
        try:
            h = hashlib.sha256()
            recs = plan_records(plan)
            lines = [encode_line(r) for r in recs]
            for ln in lines:
                h.update(ln)
            lines.append(encode_line({"t": "plan_end", "volumes": len(plan.volumes), "dirs": len(plan.dirs),
                                      "items": len(plan.items), "steps": len(plan.steps),
                                      "sha256": h.hexdigest()}))
            j._write_all(b"".join(lines))
            os.fsync(fd)
            DURABLE[path] = j.size
            dfd = sysops.open_dir(os.path.dirname(path))
            try:
                sysops.fsync_dir(dfd)
            finally:
                os.close(dfd)
            sysops.fallocate_keep_size(fd, RESERVE_PER_STEP * max(1, len(plan.steps)) + 4096)
        except BaseException:
            j.close()
            raise
        return j

    def _write_all(self, data: bytes) -> None:
        self.writes += 1
        try:
            faults.point("journal_write", self.writes)
            view = memoryview(data)
            while view:
                n = os.write(self.fd, view)
                self.size += n
                view = view[n:]
        except OSError as e:
            raise JournalError(e.errno, f"journal write failed: {e.strerror}") from e

    def _sync(self) -> None:
        try:
            os.fdatasync(self.fd)
        except OSError as e:
            raise JournalError(e.errno, f"journal sync failed: {e.strerror}") from e
        DURABLE[self.path] = self.size
        self._unsynced = 0
        self._last_sync = time.monotonic()

    def _maybe_sync(self) -> None:
        self._unsynced += 1
        if self._unsynced >= SYNC_EVERY_OPS or time.monotonic() - self._last_sync >= SYNC_EVERY_S:
            self._sync()

    def on_disk(self) -> bool:
        """The open journal is still the file at its path: not deleted, moved away or replaced.

        A record written to a journal nobody can find again is no record (§5.14).
        """
        try:
            st = os.fstat(self.fd)
            at = os.lstat(self.path)
        except OSError:
            return False
        return st.st_nlink > 0 and (at.st_dev, at.st_ino) == (st.st_dev, st.st_ino)

    def op(self, n: int, s: int, rev: bool, strict: bool) -> None:
        self._write_all(encode_line({"t": "op", "n": n, "s": s, "rev": rev}))
        if strict:
            self._sync()

    def ok(self, n: int, strict: bool) -> None:
        self._write_all(encode_line({"t": "ok", "n": n}))
        if not strict:
            self._maybe_sync()

    def fail(self, n: int, errno: int | None, text: str) -> None:
        self._write_all(encode_line({"t": "fail", "n": n, "errno": errno, "text": text}))
        self._sync()

    def note(self, what: str, **data: Any) -> None:
        """Extra durable facts (e.g. an unrecognised file found at a name)."""
        rec = {"t": "note", "what": what}
        for k, v in data.items():
            if isinstance(v, bytes):
                put(rec, k, v)
            else:
                rec[k] = v
        self._write_all(encode_line(rec))
        self._sync()

    def state(self, state: str, counts: dict[str, int]) -> None:
        faults.point("before_state")
        self._write_all(encode_line({"t": "state", "state": state, "counts": counts}))
        try:
            os.fsync(self.fd)
        except OSError as e:
            raise JournalError(e.errno, f"journal sync failed: {e.strerror}") from e
        DURABLE[self.path] = self.size

    @classmethod
    def reopen(cls, path: bytes) -> "Journal":
        """Open an existing journal to append (recovery marking a batch resolved).

        Raises LockBusy-like BlockingIOError if its executor is still alive.
        """
        if os.path.dirname(path) != journal_dir():
            raise ValueError("not one of our journals")
        fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            j = cls(path, fd)
            j.size = os.fstat(fd).st_size
            if j.size and os.pread(fd, 1, j.size - 1) != b"\n":
                # a torn last line: end it, or the next record would fuse with it and be lost
                j._write_all(b"\n")
                j._sync()
            return j
        except BaseException:
            os.close(fd)
            raise

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            os.close(self.fd)


# --- reading (recovery, history, tests) -----------------------------------------------------


@dataclass
class JournalData:
    path: bytes
    records: list[dict] = field(default_factory=list)
    plan_complete: bool = False       # plan_end present and its sha256 matches
    torn_tail: bool = False           # last line unreadable (ignored)
    corrupt_line: int | None = None   # 0-based index of an unreadable line that is not the last
    corrupt_in_plan: bool = False

    def of(self, t: str) -> list[dict]:
        return [r for r in self.records if r.get("t") == t]

    @property
    def header(self) -> dict | None:
        h = self.of("header")
        return h[0] if h else None

    @property
    def final_state(self) -> str | None:
        s = self.of("state")
        return s[-1]["state"] if s else None


def read(path: bytes) -> JournalData:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        chunks = []
        while True:
            b = os.read(fd, 1 << 20)
            if not b:
                break
            chunks.append(b)
    finally:
        os.close(fd)
    raw = b"".join(chunks)
    jd = JournalData(path)
    lines = raw.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
        complete_last = True
    else:
        complete_last = False
    h = hashlib.sha256()
    in_plan = True
    only_states_after = True          # after the damage: nothing but final-state records
    for idx, ln in enumerate(lines):
        last = idx == len(lines) - 1
        if jd.corrupt_line is not None:
            # after damage only intact final-state records count (recovery may have appended
            # "set_aside" or "abandoned" to a damaged journal)
            try:
                rec = decode_line(ln)
            except (ValueError, UnicodeDecodeError):
                only_states_after = False
                continue
            if rec.get("t") == "state":
                jd.records.append(rec)
            else:
                only_states_after = False
            continue
        try:
            rec = decode_line(ln)
        except (ValueError, UnicodeDecodeError):
            if last:
                jd.torn_tail = True
                break
            jd.corrupt_line = idx
            jd.corrupt_in_plan = in_plan
            continue
        if last and not complete_last:
            # a final line without its newline may be torn even if it parses; it is still usable
            pass
        if rec.get("t") == "plan_end":
            jd.plan_complete = rec.get("sha256") == h.hexdigest()
            if not jd.plan_complete:
                jd.corrupt_line = idx
                jd.corrupt_in_plan = True
                continue
            in_plan = False
        elif in_plan:
            h.update(ln + b"\n")
        jd.records.append(rec)
    if jd.corrupt_line is not None and not jd.corrupt_in_plan and only_states_after:
        # the damaged line was the executor's last write (a torn tail); only recovery's marks
        # follow it. The op log simply ends there.
        jd.corrupt_line = None
        jd.torn_tail = True
    return jd


def is_locked(path: bytes) -> bool:
    """True if a live executor holds this journal (PLAN §5.13)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return False
        except BlockingIOError:
            return True
    finally:
        os.close(fd)


def list_journals() -> list[bytes]:
    d = journal_dir()
    return sorted(os.path.join(d, n) for n in os.listdir(d) if n.endswith(b".jsonl"))

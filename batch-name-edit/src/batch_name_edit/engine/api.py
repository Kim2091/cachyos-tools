"""The engine's public surface (PLAN §3.3). GUI and CLI call only this module.

Grows milestone by milestone; M1 provides scanning and ``fs_check``.
"""

from __future__ import annotations

import os
from typing import Sequence

from . import scan as _scan
from . import sysops
from .fs_allowlist import ALLOWLIST
from .fsinfo import FsInfo
from .model import Snapshot

ScanOptions = _scan.ScanOptions
ScanError = _scan.ScanError
ScanCancelled = _scan.ScanCancelled


def scan_items(paths: Sequence[bytes], cwd: bytes | None = None) -> Snapshot:
    return _scan.scan_items(paths, cwd)


def scan_folder(root: bytes, opts: ScanOptions | None = None) -> Snapshot:
    return _scan.scan_folder(root, opts)


def fs_check(path: bytes) -> dict:
    """Why the filesystem holding ``path`` is or is not supported (CLI ``fs-check``).

    For a folder, reports that folder. For anything else (file, symlink, missing name), reports
    the folder it is in, since that is where a rename happens. Never follows the last component.
    """
    p = _scan.strip_trailing_slashes(path)
    target = None
    if p in (b"", b"/") or os.path.basename(p) in (b".", b".."):
        target = os.path.realpath(p or b".")
    else:
        parent, base = _scan.split_item_path(p)
        try:
            fd = sysops.open_dir(parent)
        except OSError as e:
            raise ScanError(f"{os.fsdecode(path)}: cannot open its folder: {e.strerror}") from e
        try:
            st = sysops.statx_or_none(fd, base)
        finally:
            os.close(fd)
        target = os.path.join(parent, base) if st is not None and st.is_dir else parent
    info = FsInfo()
    d = _scan.describe_dir(target, info)
    v = d.volume
    entry = ALLOWLIST.get(v.fstype)
    fd = sysops.open_dir(d.path)
    try:
        casefold = sysops.dir_is_casefolded(fd)
    finally:
        os.close(fd)
    return {
        "folder": os.fsdecode(d.path),
        "fstype": v.fstype,
        "mountpoint": os.fsdecode(v.mountpoint),
        "source": v.source,
        "volume_uuid": v.uuid,
        "supported": v.allowlisted and not v.read_only,
        "allowlisted": v.allowlisted,
        "refusal": v.refusal if not v.allowlisted else ("the filesystem is mounted read-only" if v.read_only else None),
        "read_only": v.read_only,
        "identity": v.identity.value,
        "name_rules": v.name_rules.value,
        "journaled": v.journaled,
        "case_rule": d.case_rule.value,
        "collision_key_rule": d.key_rule.value,
        "casefold_flag": casefold,
        "name_max": d.name_max,
        "writable": d.writable,
        "evidence": list(entry.evidence) if entry else [],
        "notes": entry.notes if entry else "",
    }


# --- M6: preview, plan, execute, recovery, history (used by the CLI and later the GUI) -----------

import fnmatch as _fnmatch
import json as _json
import secrets as _secrets
import shlex as _shlex
import time as _time
from dataclasses import dataclass as _dataclass

from . import history as _history
from . import pending as _pending
from . import recovery as _recovery
from .executor import ExecOptions, RunReport, execute as _execute
from .model import FrozenContext, Kind, Preview, Recipe, Step
from .pairs import PairsError, bind_lines, match_pairs, parse_pairs
from .pipeline import evaluate as _evaluate
from .planner import OperationPlan, PlanError, build_plan as _build_plan
from .presets import PresetError, loads as _recipe_loads
from .validate import ValidateOptions, required_acks, validate as _validate

__all__ = ["ExecOptions", "OperationPlan", "PairsError", "PlanError", "PresetError", "Preview", "PreviewResult",
           "Recipe", "RunReport", "ScanCancelled", "ScanError", "ScanOptions", "Step", "StepSpecError"]


class StepSpecError(ValueError):
    pass


def local_tz() -> str:
    """IANA name of the local zone (TZ, then /etc/localtime), else UTC."""
    tz = os.environ.get("TZ", "").lstrip(":")
    if tz and "/" in tz and not tz.startswith("/"):
        return tz
    try:
        target = os.readlink("/etc/localtime")
        i = target.find("zoneinfo/")
        if i >= 0:
            return target[i + len("zoneinfo/"):]
    except OSError:
        pass
    return "UTC"


def make_context(pairs: dict[bytes, bytes] | None = None, clipboard: str | None = None) -> FrozenContext:
    return FrozenContext(_time.time_ns(), local_tz(), clipboard, _secrets.token_bytes(32), dict(pairs or {}))


def _value(text: str):
    try:
        return _json.loads(text)
    except ValueError:
        return text


def parse_step(spec: str) -> Step:
    """``KIND`` / ``KIND:key=val,key=val`` (``\\,`` for a literal comma; values are JSON if they
    parse, else text) / ``KIND:{json object}``."""
    kind, sep, rest = spec.partition(":")
    kind = kind.strip()
    if not kind:
        raise StepSpecError(f"bad step {spec!r}: no kind")
    params: dict = {}
    rest = rest.strip()
    if sep and rest.startswith("{"):
        try:
            params = _json.loads(rest)
        except ValueError as e:
            raise StepSpecError(f"bad step {spec!r}: {e}") from None
        if not isinstance(params, dict):
            raise StepSpecError(f"bad step {spec!r}: parameters must be an object")
    elif rest:
        parts, cur, esc = [], "", False
        for ch in rest:
            if esc:
                cur += ch
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == ",":
                parts.append(cur)
                cur = ""
            else:
                cur += ch
        parts.append(cur)
        for p in parts:
            k, eq, v = p.partition("=")
            if not eq or not k.strip():
                raise StepSpecError(f"bad step {spec!r}: expected key=value, got {p!r}")
            params[k.strip()] = _value(v)
    return Step(kind, True, params)


def load_recipe_file(path: bytes) -> Recipe:
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    try:
        data = b""
        while True:
            b = os.read(fd, 1 << 20)
            if not b:
                break
            data += b
            if len(data) > 4 << 20:
                raise PresetError("recipe file too large")
    finally:
        os.close(fd)
    return _recipe_loads(data.decode("utf-8"))


@_dataclass
class PreviewResult:
    snapshot: Snapshot
    preview: Preview
    context: FrozenContext

    def acks_needed(self) -> set[str]:
        return required_acks(self.preview)


def _vopts(allow_protected: bool, windows_safe: bool) -> ValidateOptions:
    return ValidateOptions(windows_safe=windows_safe, allow_protected=allow_protected, euid=os.geteuid())


def preview_items(paths, recipe: Recipe, ctx: FrozenContext | None = None, allow_protected: bool = False,
                  windows_safe: bool = False) -> PreviewResult:
    """The given paths are the selection, in the given order (CLI ITEMS...)."""
    snap = scan_items(list(paths))
    ctx = ctx or make_context()
    sel = tuple(range(len(snap.entries)))
    pv = _validate(snap, _evaluate(snap, recipe, ctx, sel), _vopts(allow_protected, windows_safe))
    return PreviewResult(snap, pv, ctx)


def preview_folder(root: bytes, recipe: Recipe, recursive: bool = False, masks: tuple[str, ...] = (),
                   kinds: str = "files", include_hidden: bool = False, ctx: FrozenContext | None = None,
                   allow_protected: bool = False, windows_safe: bool = False) -> PreviewResult:
    """``--in DIR``: entries of the folder (``kinds``: files | folders | both) matching the masks."""
    snap = scan_folder(root, ScanOptions(recursive=recursive, include_hidden=include_hidden))
    ctx = ctx or make_context()
    want = {"files": {Kind.FILE, Kind.SYMLINK, Kind.OTHER}, "folders": {Kind.DIR},
            "both": {Kind.FILE, Kind.SYMLINK, Kind.OTHER, Kind.DIR}}[kinds]

    def masked(name: bytes) -> bool:
        if not masks:
            return True
        n = os.fsdecode(name).lower()
        return any(_fnmatch.fnmatchcase(n, m.lower()) for m in masks)
    sel = tuple(e.id for e in snap.entries if e.kind in want and masked(e.name))
    pv = _validate(snap, _evaluate(snap, recipe, ctx, sel), _vopts(allow_protected, windows_safe))
    return PreviewResult(snap, pv, ctx)


def preview_selection(snapshot: Snapshot, recipe: Recipe, selection: Sequence[int], ctx: FrozenContext | None = None,
                      allow_protected: bool = False, windows_safe: bool = False) -> PreviewResult:
    """The GUI's preview: exactly these entries of an existing scan, in this order (the display
    order, so numbering follows the sort). An empty selection gives an empty preview."""
    ctx = ctx or make_context()
    pv = _validate(snapshot, _evaluate(snapshot, recipe, ctx, tuple(selection)), _vopts(allow_protected, windows_safe))
    return PreviewResult(snapshot, pv, ctx)


def preview_pairs(data: bytes, base_dir: bytes, allow_protected: bool = False) -> tuple[PreviewResult, list[bytes]]:
    """Imported pairs: the old paths are the selection. Returns the result and unmatched pairs."""
    pairs = parse_pairs(data, base_dir)
    present = sorted(p for p in pairs if os.path.lexists(p))
    if not present:
        raise PairsError(["none of the old names exist"])
    snap = scan_items(present)
    ctx = make_context(pairs=pairs)
    sel, unmatched = match_pairs(pairs, snap)
    pv = _validate(snap, _evaluate(snap, Recipe(), ctx, tuple(sel)), _vopts(allow_protected, False))
    return PreviewResult(snap, pv, ctx), unmatched


def explain(snapshot: Snapshot, recipe: Recipe, selection: Sequence[int], ctx: FrozenContext, entry_id: int
            ) -> list[tuple[str, str]]:
    """"Why this name?": (step kind, name after it) for one selected entry, as the preview
    computes it (same selection, order and context). The first item is ("start", old name)."""
    trace: list[tuple[str, str]] = []
    _evaluate(snapshot, recipe, ctx, tuple(selection), trace_id=entry_id, trace=trace)
    return trace


def plan(result: PreviewResult, acks=()) -> OperationPlan:
    return _build_plan(result.snapshot, result.preview, acks)


def run(plan_: OperationPlan, opts: ExecOptions | None = None) -> RunReport:
    """Execute, refusing while an interrupted batch is unresolved (exit 5)."""
    opts = opts or ExecOptions()
    opts.refuse_if_unresolved = True
    return _execute(plan_, opts)


write_pending_plan = _pending.write_plan
read_pending_plan = _pending.read_plan
discard_pending_plan = _pending.discard
PlanFileError = _pending.PlanFileError

# recovery and history
unresolved = _recovery.unresolved_families
family_for = _recovery.family_for
assess = _recovery.assess
resolve = _recovery.resolve
RecoveryError = _recovery.RecoveryError
mark_abandoned_trivial = _recovery.mark_abandoned_trivial
unreadable_journals = _recovery.unreadable_journals
history_entries = _history.entries
check_undo = _history.check_undo
undo = _history.undo
UndoRefused = _history.UndoRefused
WEAK_ACK = _history.WEAK_ACK
prune_history = _history.prune


def journal_records(batch_id: str) -> list[dict]:
    from . import journal as _j
    return _j.read(_j.journal_path(batch_id)).records


def _sh_word(b: bytes) -> tuple[str, bool]:
    """Quote for a shell; True if bash-only $'...' quoting was needed."""
    try:
        s = b.decode("utf-8")
        if all(c.isprintable() for c in s):
            return _shlex.quote(s), False
    except UnicodeDecodeError:
        pass
    out = "$'"
    for byte in b:
        c = chr(byte)
        if c == "'":
            out += "\\'"
        elif c == "\\":
            out += "\\\\"
        elif 0x20 <= byte < 0x7f:
            out += c
        else:
            out += f"\\x{byte:02x}"
    return out + "'", True


def export_sh(batch_id: str, undo: bool = False) -> str:
    """A commented script doing (or, with ``undo``, undoing) a batch by hand with ``mv -nT``.

    Steps in executable order; ``-n`` never overwrites and ``-T`` never moves into an existing
    directory. Undo is the batch's steps reversed, in reverse order: the parent folders come
    back first, so the recorded folder paths are valid again for the steps inside them.
    """
    fam = _recovery.family_for(batch_id)
    b = fam.root
    if not b.plan_complete:
        raise _recovery.RecoveryError("this journal has no complete plan")
    steps = [b.steps[k] for k in sorted(b.steps)]
    if undo:
        steps = [dict(s, **{"from": s["to"], "to": s["from"]}) for s in reversed(steps)]
    lines, bash = [], False
    for s in steps:
        d = b.dirs[s["d"]]["path"]
        src, b1 = _sh_word(os.path.join(d, s["from"]))
        dst, b2 = _sh_word(os.path.join(d, s["to"]))
        bash |= b1 or b2
        lines.append(f"step {src} {dst}")
    head = ["#!/bin/bash" if bash else "#!/bin/sh",
            f"# Batch Name Edit, batch {batch_id}: {'undo' if undo else 'the renames'} as plain mv commands.",
            "# -n: never overwrite an existing name; -T: never move into an existing folder.",
            "# GNU mv -n skips an existing target without failing, so each step also checks that the",
            "# source is gone, and the script stops at the first step that did not happen.",
            "# Check every line before running it. It assumes nothing else changed since the batch."]
    if bash:
        head.append("# Some names contain control characters or bytes that are not UTF-8: run this with bash,")
        head.append("# plain sh does not understand the $'...' quoting used for them.")
    head.append("set -u")
    head.append("step() {")
    head.append("    mv -nT -- \"$1\" \"$2\" && [ ! -e \"$1\" ] && [ ! -L \"$1\" ] && return 0")
    head.append("    echo \"stopped: could not rename $1 to $2 (nothing was overwritten)\" >&2")
    head.append("    exit 1")
    head.append("}")
    return "\n".join(head + lines) + "\n"

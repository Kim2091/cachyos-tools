"""batch-name-edit-cli (PLAN §3.3). Thin: argument parsing and output only; all work is engine.api.

Exit codes: 0 done · 1 usage · 2 validation errors / refused, nothing touched · 3 failed and
fully rolled back · 4 stopped or interrupted, see ``recover`` · 5 refused: an unresolved
interrupted batch exists.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import signal
import threading
import sys
import time

from batch_name_edit.engine import api
from batch_name_edit.engine.model import Recipe

from .inhibit import inhibit

EXIT_OK, EXIT_USAGE, EXIT_VALIDATION, EXIT_ROLLED_BACK, EXIT_STOPPED, EXIT_UNRESOLVED = range(6)
PROG = "batch-name-edit-cli"


def _arg_bytes(s: str) -> bytes:
    return os.fsencode(s)  # argv was decoded with surrogateescape; this restores the exact bytes


def _show(b: bytes | None) -> str:
    """Bytes for a human: undecodable bytes and control characters made visible."""
    if b is None:
        return "?"
    out = []
    for c in os.fsdecode(b):
        o = ord(c)
        if 0xDC80 <= o <= 0xDCFF:
            out.append(f"\\x{o - 0xDC00:02x}")
        elif not c.isprintable():
            out.append(f"\\u{o:04x}" if o > 0xFF else f"\\x{o:02x}")
        else:
            out.append(c)
    return "".join(out)


def _j(b: bytes | None, key: str, rec: dict) -> None:
    """Put bytes into a JSON record: text if UTF-8, else ``<key>_b64``."""
    if b is None:
        rec[key] = None
        return
    try:
        rec[key] = b.decode("utf-8")
    except UnicodeDecodeError:
        rec[key + "_b64"] = base64.b64encode(b).decode("ascii")


def err(msg: str) -> None:
    print(f"{PROG}: {msg}", file=sys.stderr)


# --- the interrupted-batch gate (§5.10: checked by every command) ----------------------------------


def _gate(blocking: bool) -> int | None:
    """Mark journals that never started as abandoned; report unresolved batches.

    Returns EXIT_UNRESOLVED if ``blocking`` and an unresolved batch exists."""
    try:
        api.mark_abandoned_trivial()
    except Exception:          # the lock is busy (another run): classification only, never fatal
        pass
    fams = api.unresolved(include_set_aside=False)
    if not fams:
        return None
    ids = ", ".join(f.batch_id[:8] for f in fams)
    msg = (f"an interrupted batch needs attention ({ids}). "
           f"Run '{PROG} recover --list' to see it, then --rollback, --finish or --set-aside.")
    if blocking:
        err(msg + " Nothing was renamed.")
        return EXIT_UNRESOLVED
    err("warning: " + msg)
    return None


# --- preview / rename -------------------------------------------------------------------------------


def _recipe(a) -> Recipe:
    if a.recipe and a.step:
        raise api.StepSpecError("use either --recipe or --step, not both")
    if a.recipe:
        return api.load_recipe_file(_arg_bytes(a.recipe))
    return Recipe(tuple(api.parse_step(s) for s in (a.step or [])))


def _kinds(a) -> str:
    return "folders" if a.folders else "both" if a.both else "files"


def _preview(a) -> api.PreviewResult:
    rec = _recipe(a)
    if a.items and a.in_dir:
        raise api.StepSpecError("give either ITEMS or --in DIR, not both")
    if a.in_dir:
        return api.preview_folder(_arg_bytes(a.in_dir), rec, recursive=a.recursive, masks=tuple(a.mask or ()),
                                  kinds=_kinds(a), include_hidden=a.hidden, allow_protected=a.allow_protected,
                                  windows_safe=a.windows_safe)
    if a.recursive or a.mask or a.folders or a.both:
        raise api.StepSpecError("-r, --mask, --files, --folders and --both go with --in DIR")
    return api.preview_items([_arg_bytes(x) for x in a.items], rec, allow_protected=a.allow_protected,
                             windows_safe=a.windows_safe)


def _print_preview(res: api.PreviewResult, as_json: bool) -> tuple[int, int]:
    snap, pv = res.snapshot, res.preview
    changed = errors = 0
    for row in pv.rows:
        e = snap.entries[row.entry_id]
        path = snap.path_of(e)
        changed += row.changed
        bad = any(d.severity == "ERROR" for d in row.diagnostics)
        errors += bad
        if as_json:
            rec = {"t": "row", "changed": row.changed,
                   "diagnostics": [{"severity": d.severity, "code": d.code, "message": d.message}
                                   for d in row.diagnostics]}
            _j(path, "path", rec)
            _j(e.name, "old", rec)
            _j(row.new_bytes, "new", rec)
            print(json.dumps(rec, ensure_ascii=False))
            continue
        mark = "!" if bad else "?" if any(d.severity == "ACK" for d in row.diagnostics) else " "
        if row.changed:
            print(f"{mark} {_show(path)}  ->  {_show(row.new_bytes)}")
        else:
            print(f"{mark} {_show(path)}  (unchanged)")
        for d in row.diagnostics:
            print(f"      {d.severity} {d.code}: {d.message}")
    for d in pv.diagnostics:
        errors += d.severity == "ERROR"
        if as_json:
            print(json.dumps({"t": "diagnostic", "severity": d.severity, "code": d.code, "message": d.message}))
        else:
            print(f"  {d.severity} {d.code}: {d.message}")
    acks = sorted(res.acks_needed())
    if as_json:
        print(json.dumps({"t": "summary", "selected": len(pv.rows), "changed": changed, "errors": errors,
                          "acks_needed": acks}))
    else:
        print(f"\n{len(pv.rows)} selected, {changed} to rename, {errors} with errors"
              + (f"; needs --ack {','.join(acks)}" if acks else ""))
    return changed, errors


def cmd_preview(a) -> int:
    _gate(blocking=False)
    try:
        res = _preview(a)
    except (api.StepSpecError, api.PresetError, api.ScanError, OSError, UnicodeDecodeError) as e:
        err(str(e))
        return EXIT_USAGE
    _, errors = _print_preview(res, a.json)
    return EXIT_VALIDATION if errors else EXIT_OK


def _confirm(question: str) -> bool | None:
    """True/False from a TTY; None if there is no TTY to ask on."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return None
    try:
        return input(question + " [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def _acks(a) -> set[str]:
    out = set()
    for x in getattr(a, "ack", None) or ():
        out.update(c.strip() for c in x.split(",") if c.strip())
    return out


def _report(rep: api.RunReport, a, what: str) -> int:
    counts: dict[str, int] = {}
    for res in rep.items.values():
        counts[res.status] = counts.get(res.status, 0) + 1
    if getattr(a, "json", False):
        print(json.dumps({"t": "result", "batch_id": rep.batch_id, "state": rep.state, "exit_code": rep.exit_code,
                          "refused": [r for _, r in rep.refused], "failure": rep.failure.text if rep.failure else None,
                          "journal_unfinished": rep.journal_unfinished, "journal_lost": rep.journal_lost,
                          "counts": counts}, ensure_ascii=False))
        return rep.exit_code
    if rep.state == "blocked":
        for _, r in rep.refused:
            err(r)
        return rep.exit_code
    if rep.state == "refused":
        err("nothing was renamed:")
        for _, r in rep.refused:
            print(f"  {r}", file=sys.stderr)
        return rep.exit_code
    summary = ", ".join(f"{n} {k.lower().replace('_', ' ')}" for k, n in sorted(counts.items()))
    words = {"complete": f"{what} done", "rolled_back": f"{what} failed and was fully undone",
             "stopped": f"{what} stopped", "interrupted": f"{what} interrupted",
             "rollback_incomplete": f"{what} failed and could not be fully undone"}
    print(f"{words.get(rep.state, rep.state)}: {summary} (batch {rep.batch_id})")
    if rep.failure:
        print(f"  reason: {rep.failure.text}")
    for p, n in rep.unrecognised:
        print(f"  left untouched, not ours: {_show(os.path.join(p, n))}")
    for i, res in sorted(rep.items.items()):
        if res.status in ("FAILED", "UNKNOWN", "LEFT_AT"):
            print(f"  item {i}: {res.status.lower().replace('_', ' ')} {_show(res.at)} {res.text}".rstrip())
    if rep.journal_lost:
        print("  the journal file was deleted or moved while this ran: this batch cannot be undone or")
        print("  recovered by Batch Name Edit. Names as they are now:")
        for i, res in sorted(rep.items.items()):
            if res.status == "RENAMED":
                print(f"  item {i}: renamed, now {_show(res.at)}")
        return rep.exit_code
    if rep.journal_unfinished:
        print(f"  the journal could not be finished; run '{PROG} recover --list'")
    if rep.state in ("interrupted", "rollback_incomplete"):
        print(f"  to resolve: {PROG} recover --list")
    elif rep.state == "stopped":
        print(f"  to put back what was renamed: {PROG} undo {rep.batch_id}")
    return rep.exit_code


def cmd_rename(a) -> int:
    if (rc := _gate(blocking=True)) is not None:
        return rc
    try:
        res = _preview(a)
    except (api.StepSpecError, api.PresetError, api.ScanError, OSError, UnicodeDecodeError) as e:
        err(str(e))
        return EXIT_USAGE
    return _rename_from(res, a)


def _rename_from(res: api.PreviewResult, a) -> int:
    if a.yes:
        changed = sum(r.changed for r in res.preview.rows)
        errors = res.preview.has_errors
        if errors:
            _print_preview(res, False)
    else:
        changed, errors = _print_preview(res, False)
    if errors:
        err("the preview has errors; nothing was renamed")
        return EXIT_VALIDATION
    if not changed:
        err("nothing to rename")
        return EXIT_OK
    missing = res.acks_needed() - _acks(a)
    if missing:
        err(f"needs acknowledgement: --ack {','.join(sorted(missing))} (see the diagnostics)")
        return EXIT_VALIDATION
    if not a.yes:
        ok = _confirm(f"Rename {changed} item(s)?")
        if ok is None:
            err("not a terminal: add --yes to rename without asking")
            return EXIT_USAGE
        if not ok:
            return EXIT_OK
    try:
        plan = api.plan(res, _acks(a))
    except api.PlanError as e:
        err(str(e))
        return EXIT_VALIDATION
    opts = api.ExecOptions(on_error=a.on_error, handle_signals=True)
    with inhibit("Renaming files"):
        rep = api.run(plan, opts)
    return _report(rep, a, "rename")


def cmd_pairs(a) -> int:
    if (rc := _gate(blocking=True)) is not None:
        return rc
    try:
        fd = os.open(_arg_bytes(a.file), os.O_RDONLY | os.O_CLOEXEC)
        try:
            data = b""
            while chunk := os.read(fd, 1 << 20):
                data += chunk
                if len(data) > 64 << 20:
                    raise api.PairsError(["the pairs file is too large"])
        finally:
            os.close(fd)
        res, unmatched = api.preview_pairs(data, os.fsencode(os.getcwd()), allow_protected=a.allow_protected)
    except (api.PairsError, api.ScanError, OSError) as e:
        err(str(e))
        return EXIT_USAGE
    for p in unmatched:
        print(f"  no such item, pair ignored: {_show(p)}")
    return _rename_from(res, a)


# --- history / undo / recover / journal -----------------------------------------------------------------


def _find_batch(prefix: str) -> str:
    ids = [e.batch_id for e in api.history_entries() if e.batch_id.startswith(prefix)]
    if not ids:
        raise LookupError(f"no batch {prefix!r}")
    if len(ids) > 1:
        raise LookupError(f"{prefix!r} matches {len(ids)} batches; give more of the id")
    return ids[0]


def cmd_history(a) -> int:
    _gate(blocking=False)
    es = api.history_entries()
    if a.limit:
        es = es[: a.limit]
    for e in es:
        if a.json:
            print(json.dumps({"batch_id": e.batch_id, "kind": e.kind, "parent": e.parent, "created_utc": e.created,
                              "state": e.state, "counts": e.counts, "items": e.items, "undone_by": e.undone_by,
                              "folders": [os.fsdecode(f) for f in e.folders]}, ensure_ascii=False))
            continue
        when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e.created))
        extra = f" (undone by {e.undone_by[:8]})" if e.undone_by else ""
        of = f" of {e.parent[:8]}" if e.parent else ""
        folders = ", ".join(_show(f) for f in e.folders[:2]) + (" ..." if len(e.folders) > 2 else "")
        print(f"{e.batch_id[:8]}  {when}  {e.kind + of:<20} {e.state or 'unfinished':<20} "
              f"{e.items:>6} items  {folders}{extra}")
    return EXIT_OK


def cmd_undo(a) -> int:
    if (rc := _gate(blocking=True)) is not None:
        return rc
    try:
        if a.batch:
            bid = _find_batch(a.batch)
        else:
            # the newest batch that left something renamed (rolled back / abandoned ones did not)
            cands = [e for e in api.history_entries() if e.kind in ("rename", "undo")
                     and e.state in ("complete", "stopped") and not e.undone_by]
            if not cands:
                err("nothing to undo")
                return EXIT_USAGE
            bid = cands[0].batch_id
    except LookupError as e:
        err(str(e))
        return EXIT_USAGE
    chk = api.check_undo(bid)
    if chk.refusal:
        err(f"cannot undo {bid[:8]}: {chk.refusal}")
        return EXIT_VALIDATION
    for i, why in sorted(chk.problems.items()):
        p = chk.assessment.items[i]
        print(f"  does not match: {_show(os.path.join(p.dir_ref, p.new))}: {why}")
    if chk.problems and not a.only_matching:
        err(f"undo refused: {len(chk.problems)} item(s) changed since the batch; "
            f"{len(chk.matching)} can be undone on their own with --only-matching")
        return EXIT_VALIDATION
    missing = chk.needs_ack - _acks(a)
    if missing:
        err(f"items on this drive are matched by name, size and date only: add --ack {','.join(sorted(missing))}")
        return EXIT_VALIDATION
    n = len(chk.matching) if chk.problems else chk.to_move
    if not a.yes:
        ok = _confirm(f"Undo batch {bid[:8]}: put {n} item(s) back?")
        if ok is None:
            err("not a terminal: add --yes to undo without asking")
            return EXIT_USAGE
        if not ok:
            return EXIT_OK
    try:
        with inhibit("Undoing renames"):
            rep = api.undo(bid, api.ExecOptions(handle_signals=True), only_matching=a.only_matching, acks=_acks(a))
    except api.UndoRefused as e:
        err(f"undo refused: {e}")
        return EXIT_VALIDATION
    return _report(rep, a, "undo")


def _list_families(fams, as_json: bool) -> int:
    for p in api.unreadable_journals():
        # no readable header means its plan was never complete, so no rename can have run (I3)
        msg = "journal cannot be read; nothing can be recovered from it"
        if as_json:
            print(json.dumps({"unreadable_journal": os.fsdecode(p), "text": msg}, ensure_ascii=False))
        else:
            print(f"{_show(p)}: {msg}")
    if not fams:
        if not as_json:
            print("no interrupted batches")
        return EXIT_OK
    for f in fams:
        asm = api.assess(f)
        if as_json:
            print(json.dumps({"batch_id": f.batch_id, "created_utc": f.root.created, "state": f.root.state,
                              "classification": asm.classification, "reasons": asm.reasons,
                              "can_rollback": asm.can_undo, "can_finish": asm.can_finish,
                              "restorable": len(asm.restorable)}, ensure_ascii=False))
            continue
        when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(f.root.created))
        print(f"{f.batch_id}  {when}  {f.root.kind}  {asm.classification}"
              + ("  (set aside)" if f.root.state == "set_aside" else ""))
        for p in asm.items.values():
            where = _show(os.path.join(p.dir_now, p.at)) if p.found else f"NOT FOUND ({p.why})"
            print(f"    {_show(p.old)} -> {_show(p.new)}: now {where}")
        for r in asm.reasons:
            print(f"    {r}")
        opts = [o for o, ok in (("--rollback", asm.can_undo or asm.classification in ("untouched", "abandoned")),
                                ("--finish", asm.can_finish or asm.classification == "done"),
                                ("--restore-safe", asm.classification == "inconsistent" and bool(asm.restorable)),
                                ("--set-aside", f.root.state != "set_aside")) if ok]
        print(f"    options: {' '.join(opts)}")
    return EXIT_OK


def cmd_recover(a) -> int:
    fams = api.unresolved(include_set_aside=True)
    actions = [x for x in ("rollback", "finish", "restore_safe", "set_aside") if getattr(a, x)]
    if not actions or a.list:
        return _list_families(fams, a.json)
    if len(actions) > 1:
        err("choose one of --rollback, --finish, --restore-safe, --set-aside")
        return EXIT_USAGE
    sel = [f for f in fams if f.batch_id.startswith(a.batch)] if a.batch else fams
    if len(sel) != 1:
        err("no such interrupted batch" if not sel else "several interrupted batches: give the batch id")
        return EXIT_USAGE
    fam = sel[0]
    action = {"rollback": "undo", "finish": "finish", "restore_safe": "restore_safe",
              "set_aside": "set_aside"}[actions[0]]
    asm = api.assess(fam)
    if action == "undo" and asm.classification in ("untouched", "abandoned"):
        action = "abandon"
    if action not in ("set_aside", "abandon") and not a.yes:
        ok = _confirm(f"{actions[0].replace('_', ' ').capitalize()} batch {fam.batch_id[:8]}?")
        if ok is None:
            err("not a terminal: add --yes")
            return EXIT_USAGE
        if not ok:
            return EXIT_OK
    try:
        with inhibit("Recovering an interrupted rename"):
            out = api.resolve(fam, action, api.ExecOptions(handle_signals=True))
    except api.RecoveryError as e:
        err(str(e))
        return EXIT_VALIDATION
    if out.report is not None:
        rc = _report(out.report, a, "recovery")
        if rc != EXIT_OK:
            return rc
    if out.marked:
        if not a.json:
            print(f"batch {fam.batch_id[:8]}: {out.marked.replace('_', ' ')}")
        return EXIT_OK
    if out.after is not None:
        if not a.json:
            print(f"batch {fam.batch_id[:8]} is still unresolved: {out.after.classification}")
        return EXIT_STOPPED
    return EXIT_OK


def cmd_journal(a) -> int:
    try:
        bid = _find_batch(a.batch)
    except LookupError as e:
        err(str(e))
        return EXIT_USAGE
    if a.jcmd == "export-sh":
        try:
            sys.stdout.write(api.export_sh(bid, undo=a.undo))
        except api.RecoveryError as e:
            err(str(e))
            return EXIT_VALIDATION
        return EXIT_OK
    for r in api.journal_records(bid):
        if a.json:
            print(json.dumps(r, ensure_ascii=False))
        else:
            body = {k: v for k, v in r.items() if k != "t"}
            print(f"{r.get('t'):<9} {json.dumps(body, ensure_ascii=False, sort_keys=True)}")
    return EXIT_OK


# --- exec --plan: the GUI's executor (control channel on stdin / stdout) ----------------------------------


class _Channel:
    def __init__(self):
        self.out_ok = True
        self.cancel = threading.Event()     # set by SIGUSR1 (the window's Cancel)

    def emit(self, rec: dict) -> None:
        if not self.out_ok:
            return
        try:
            sys.stdout.write(json.dumps(rec, ensure_ascii=False) + "\n")
            sys.stdout.flush()
        except OSError:
            self.out_ok = False     # the GUI is gone: keep going; decisions fall back to the safe default

    def decide(self, failure) -> str:
        cancelled = self.cancel.is_set()
        retry = failure.retryable and not cancelled         # after a Cancel there is nothing to retry
        self.emit({"event": "decision_needed", "text": failure.text, "errno": failure.errno, "phase": failure.phase,
                   "cancelled": cancelled,
                   "choices": (["retry"] if retry else []) + ["rollback", "stop"]})
        line = sys.stdin.readline()
        if not line:
            raise EOFError("control channel closed")      # the executor then rolls back
        try:
            d = json.loads(line).get("decision")
        except (ValueError, AttributeError):
            d = None
        if d == "retry" and not failure.retryable:
            return "rollback"                              # not offered: the safe default
        return d if d in ("retry", "rollback", "stop") else "rollback"


def cmd_exec(a) -> int:
    signal.signal(signal.SIGPIPE, signal.SIG_IGN)
    # SIGUSR1 = the window's Cancel: stop at the next safe point, then ask (retry is not offered).
    # SIGINT/SIGTERM/SIGHUP stay "stop now" (§5.11). Installed before "started" is reported; the
    # window sends SIGUSR1 only after that, so the default action (terminate) can never hit us.
    ch = _Channel()
    cancel_flag = ch.cancel
    signal.signal(signal.SIGUSR1, lambda *_: cancel_flag.set())
    from batch_name_edit.engine import faults
    faults.close_control_hook = lambda: (sys.stdin.close(), setattr(ch, "out_ok", False))
    path = _arg_bytes(a.plan)
    try:
        plan = api.read_pending_plan(path)
    except (api.PlanFileError, OSError) as e:
        ch.emit({"event": "result", "state": "refused", "exit_code": EXIT_VALIDATION, "refused": [str(e)]})
        return EXIT_VALIDATION

    def started(journal_path: bytes) -> None:
        api.discard_pending_plan(path)
        ch.emit({"event": "started", "batch_id": plan.batch_id, "steps": len(plan.steps)})

    def progress(done: int, total: int) -> None:
        ch.emit({"event": "progress", "done": done, "total": total})

    def decide(failure) -> str:
        if sys.stdin.closed:
            raise EOFError("control channel closed")
        return ch.decide(failure)

    opts = api.ExecOptions(handle_signals=True, decide=decide, on_started=started, progress=progress,
                           cancel=cancel_flag.is_set)
    with inhibit("Renaming files"):
        rep = api.run(plan, opts)
    counts: dict[str, int] = {}
    items = []
    for i, res in sorted(rep.items.items()):
        counts[res.status] = counts.get(res.status, 0) + 1
        rec = {"i": i, "status": res.status, "errno": res.errno, "text": res.text}
        _j(res.at, "at", rec)
        items.append(rec)
    ch.emit({"event": "result", "batch_id": rep.batch_id, "state": rep.state, "exit_code": rep.exit_code,
             "refused": [r for _, r in rep.refused], "failure": rep.failure.text if rep.failure else None,
             "rollback_batch_id": rep.rollback_batch_id, "journal_unfinished": rep.journal_unfinished,
             "journal_lost": rep.journal_lost,
             "counts": counts, "items": items})
    return rep.exit_code


def cmd_fs_check(a: argparse.Namespace) -> int:
    try:
        r = api.fs_check(_arg_bytes(a.path))
    except api.ScanError as e:
        err(str(e))
        return EXIT_USAGE
    if a.json:
        print(json.dumps(r, ensure_ascii=False))
        return EXIT_OK
    yes_no = "yes" if r["supported"] else "NO"
    lines = [
        f"Folder:           {r['folder']}",
        f"Filesystem:       {r['fstype']} on {r['source']} (mounted at {r['mountpoint']})",
        f"Supported:        {yes_no}" + ("" if r["supported"] else f" - {r['refusal']}"),
    ]
    if r["allowlisted"]:
        lines += [
            f"Volume id:        {r['volume_uuid'] or '(none; undo does not survive a remount)'}",
            f"File identity:    {'stable' if r['identity'] == 'STRONG' else 'weak (inode numbers can change)'}",
            f"Name rules:       {'Windows (no \\ : * ? \" < > |, no trailing dot or space)' if r['name_rules'] == 'WINDOWS' else 'Linux'}",
            f"Upper/lower case: {'ignored' if r['case_rule'] == 'INSENSITIVE' else 'matters' if r['case_rule'] == 'SENSITIVE' else 'unknown'} in this folder"
            + (" (collisions checked ignoring case)" if r["collision_key_rule"] != r["case_rule"] else ""),
            f"Power-cut safe:   {'yes (journaled)' if r['journaled'] else 'no: do not unplug while renaming'}",
            f"Writable:         {'yes' if r['writable'] else 'no'}",
        ]
        if r["notes"]:
            lines.append(f"Note:             {r['notes']}")
    print("\n".join(lines))
    return EXIT_OK


# --- parser -------------------------------------------------------------------------------------------------


def _selection_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("items", nargs="*", metavar="ITEMS", help="files or folders to rename (these are the selection)")
    p.add_argument("--in", dest="in_dir", metavar="DIR", help="select the entries of DIR instead of ITEMS")
    p.add_argument("-r", "--recursive", action="store_true", help="with --in: include sub-folders' entries")
    p.add_argument("--mask", action="append", metavar="GLOB", help="with --in: only names matching (repeatable)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--files", action="store_true", help="with --in: files only (default)")
    g.add_argument("--folders", action="store_true", help="with --in: folders only")
    g.add_argument("--both", action="store_true", help="with --in: files and folders")
    p.add_argument("--hidden", action="store_true", help="with --in: include hidden entries")
    p.add_argument("--recipe", metavar="FILE", help="a saved recipe (JSON)")
    p.add_argument("--step", action="append", metavar="KIND:key=val,...", help="a step (repeatable, in order)")
    p.add_argument("--allow-protected", action="store_true", help="allow renaming in protected places (ACK needed)")
    p.add_argument("--windows-safe", action="store_true", help="apply Windows name rules everywhere")


def _run_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--yes", action="store_true", help="do not ask")
    p.add_argument("--on-error", choices=("rollback", "stop"), default="rollback")
    p.add_argument("--ack", action="append", metavar="CODE,...", help="acknowledge warnings by code")
    p.add_argument("--json", action="store_true", help="print the result as JSON")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=PROG, description="Batch Name Edit, command line.")
    p.add_argument("--allow-root", action="store_true", help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="cmd", required=True)

    pv = sub.add_parser("preview", help="show what a rename would do")
    _selection_args(pv)
    pv.add_argument("--json", action="store_true")
    pv.set_defaults(func=cmd_preview)

    rn = sub.add_parser("rename", help="rename (shows the preview and asks first)")
    _selection_args(rn)
    _run_args(rn)
    rn.set_defaults(func=cmd_rename)

    pa = sub.add_parser("pairs", help="rename from a list of old -> new names (CSV, old|new, or tab)")
    pa.add_argument("file")
    pa.add_argument("--allow-protected", action="store_true")
    _run_args(pa)
    pa.set_defaults(func=cmd_pairs)

    hi = sub.add_parser("history", help="list past batches")
    hi.add_argument("--json", action="store_true")
    hi.add_argument("--limit", type=int, default=0)
    hi.set_defaults(func=cmd_history)

    un = sub.add_parser("undo", help="undo a batch (default: the newest one); undoing an undo is redo")
    un.add_argument("batch", nargs="?")
    un.add_argument("--yes", action="store_true")
    un.add_argument("--only-matching", action="store_true", help="undo only the items that still match")
    un.add_argument("--ack", action="append", metavar="CODE,...")
    un.add_argument("--json", action="store_true")
    un.set_defaults(func=cmd_undo)

    rc = sub.add_parser("recover", help="show or resolve an interrupted batch")
    rc.add_argument("batch", nargs="?")
    rc.add_argument("--list", action="store_true")
    rc.add_argument("--rollback", action="store_true", help="put back the part that was done")
    rc.add_argument("--finish", action="store_true", help="finish the rename")
    rc.add_argument("--restore-safe", action="store_true", dest="restore_safe",
                    help="put back only the items that can be put back safely")
    rc.add_argument("--set-aside", action="store_true", dest="set_aside",
                    help="leave it for later; new batches are allowed again")
    rc.add_argument("--yes", action="store_true")
    rc.add_argument("--json", action="store_true")
    rc.set_defaults(func=cmd_recover)

    jo = sub.add_parser("journal", help="look at a batch's journal")
    jsub = jo.add_subparsers(dest="jcmd", required=True)
    js = jsub.add_parser("show")
    js.add_argument("batch")
    js.add_argument("--json", action="store_true")
    je = jsub.add_parser("export-sh", help="the batch as plain 'mv -nT' commands")
    je.add_argument("batch")
    je.add_argument("--undo", action="store_true", help="the commands that undo it")
    jo.set_defaults(func=cmd_journal)

    fc = sub.add_parser("fs-check", help="why a path's filesystem is or is not supported")
    fc.add_argument("path")
    fc.add_argument("--json", action="store_true")
    fc.set_defaults(func=cmd_fs_check)

    ex = sub.add_parser("exec", help=argparse.SUPPRESS)
    ex.add_argument("--plan", required=True)
    ex.set_defaults(func=cmd_exec)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        a = parser.parse_args(argv)
    except SystemExit as e:
        return EXIT_USAGE if e.code else EXIT_OK
    from batch_name_edit.engine import faults
    faults.load_from_env()            # inert unless BNE_TESTING=1 (fault-injection tests only)
    if os.geteuid() == 0 and not a.allow_root and a.cmd != "fs-check":
        err("refusing to run as root; --allow-root overrides")
        return EXIT_USAGE
    if a.cmd in ("preview", "rename") and not a.items and not a.in_dir:
        err("nothing selected: give the ITEMS to rename, or --in DIR (it never defaults to 'everything here')")
        return EXIT_USAGE
    try:
        return a.func(a)
    except KeyboardInterrupt:
        err(f"interrupted; any batch that had started is in the journal ('{PROG} recover --list' shows it)")
        return EXIT_STOPPED


if __name__ == "__main__":
    sys.exit(main())

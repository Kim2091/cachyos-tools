"""Pre-flight validation (PLAN §5.2, §5.12). Pure: reads only the snapshot, never the disk.

ERROR blocks the batch; ACK needs an explicit acknowledgement per code; INFO is shown only.
"""

from __future__ import annotations

import os
import re
import stat
import weakref
from dataclasses import dataclass, replace

from .fsinfo import broad_key, name_key
from .model import CaseRule, Diagnostic, DirRef, Kind, NameRules, Preview, PreviewRow, Snapshot
from .protected import ProtectedPaths
from .text import split_name

WINDOWS_BAD = set('\\:*?"<>|')
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in "123456789¹²³"} | \
                   {f"LPT{i}" for i in "123456789¹²³"}
BIDI = {chr(c) for c in list(range(0x202A, 0x202F)) + list(range(0x2066, 0x206A))}
_BIDI_RE = re.compile("[" + "".join(sorted(BIDI)) + "]")
# Unicode category Cc is exactly U+0000-U+001F and U+007F-U+009F; line breaks are reported separately
_CONTROL_RE = re.compile("[\x00-\x09\x0b\x0c\x0e-\x1f\x7f-\x9f]")
PATH_MAX = 4095


@dataclass(frozen=True)
class ValidateOptions:
    windows_safe: bool = False             # apply Windows name rules everywhere
    allow_protected: bool = False          # CLI --allow-protected: overridable protections become ACK
    protected: ProtectedPaths | None = None
    euid: int | None = None


def _err(code, msg, related=()):
    return Diagnostic("ERROR", code, msg, tuple(related))


def _count(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def _ack(code, msg, related=()):
    return Diagnostic("ACK", code, msg, tuple(related))


def _info(code, msg, related=()):
    return Diagnostic("INFO", code, msg, tuple(related))


def name_diagnostics(old: bytes, new: bytes, d: DirRef, windows: bool) -> list[Diagnostic]:
    """Rules that depend only on the new name and its directory."""
    out: list[Diagnostic] = []
    if new == b"":
        return [_err("NAME_EMPTY", "the new name is empty")]
    if new in (b".", b".."):
        return [_err("NAME_DOT", f"{os.fsdecode(new)!r} cannot be used as a name")]
    if b"/" in new or b"\0" in new:
        out.append(_err("NAME_BAD_CHAR", "the new name contains '/' or a NUL character"))
    if len(new) > d.name_max:
        out.append(_err("NAME_TOO_LONG", f"the new name is too long: {len(new)} / {d.name_max} bytes"))
    text = os.fsdecode(new)
    if windows or d.name_rules is NameRules.WINDOWS:
        bad = sorted({c for c in text if c in WINDOWS_BAD or ord(c) < 32})
        if bad:
            shown = " ".join(repr(c)[1:-1] for c in bad)
            out.append(_err("NAME_WINDOWS_INVALID", f"not allowed in Windows names: {shown}"))
        if text.endswith((".", " ")):
            out.append(_err("NAME_WINDOWS_INVALID", "Windows names cannot end with a dot or a space"))
        try:
            units = len(text.encode("utf-16-le")) // 2
        except UnicodeEncodeError:
            units = 0
        if units > 255:
            out.append(_err("NAME_TOO_LONG", f"the new name is too long for this drive: {units} / 255 characters"))
        base = text.split(".", 1)[0].rstrip(" ").upper()
        if base in WINDOWS_RESERVED:
            out.append(_ack("NAME_WINDOWS_RESERVED", f"{base} is a reserved device name on Windows"))
    if old.startswith(b".") != new.startswith(b"."):
        if new.startswith(b"."):
            out.append(_ack("BECOMES_HIDDEN", "the item will become hidden (its name will start with a dot)"))
        else:
            out.append(_ack("BECOMES_VISIBLE", "the item will stop being hidden (the leading dot goes away)"))
    if text != text.strip():
        out.append(_ack("NAME_WHITESPACE", "the new name starts or ends with a space"))
    if "\n" in text or "\r" in text:
        out.append(_ack("NAME_NEWLINE", "the new name contains a line break"))
    if _CONTROL_RE.search(text):
        out.append(_ack("NAME_CONTROL", "the new name contains invisible control characters"))
    if text.startswith("-"):
        out.append(_ack("NAME_LEADING_DASH", "the new name starts with '-' (command-line tools may read it as an option)"))
    if _BIDI_RE.search(text):
        out.append(_ack("NAME_BIDI", "the new name contains text-direction characters that can disguise it"))
    if len(d.path) + 1 + len(new) > PATH_MAX:
        out.append(_ack("PATH_LONG", f"the full path will be longer than {PATH_MAX} bytes; other programs may fail on it"))
    return out


# --- per-directory key maps (cached per DirRef; the listing never changes) --------------------

_key_cache: "weakref.WeakKeyDictionary[DirRef, dict]" = weakref.WeakKeyDictionary()


def _add(m: dict, k, n: bytes) -> None:
    """Values are a bare name, or a tuple when several names share the key: a one-item list per
    name costs ~10 MB at 100 000 names. Read them back with ``_names``."""
    old = m.get(k)
    if old is None:
        m[k] = n
    elif isinstance(old, tuple):
        m[k] = old + (n,)
    else:
        m[k] = (old, n)


def _names(m: dict, k) -> tuple[bytes, ...]:
    v = m.get(k)
    if v is None:
        return ()
    return v if isinstance(v, tuple) else (v,)


def _keys(d: DirRef, rule: CaseRule) -> dict:
    c = _key_cache.setdefault(d, {})
    if rule not in c:
        m: dict = {}
        for n in d.listing:
            _add(m, name_key(n, rule), n)
        c[rule] = m
    return c[rule]


def _broad(d: DirRef) -> dict:
    c = _key_cache.setdefault(d, {})
    if "broad" not in c:
        m: dict = {}
        for n in d.listing:
            _add(m, broad_key(os.fsdecode(n)), n)
        c["broad"] = m
    return c["broad"]


def validate(snapshot: Snapshot, preview: Preview, opts: ValidateOptions = ValidateOptions()) -> Preview:
    prot = opts.protected or ProtectedPaths()
    euid = os.geteuid() if opts.euid is None else opts.euid
    extra: dict[int, list[Diagnostic]] = {}
    batch: list[Diagnostic] = []
    changed = [r for r in preview.rows if r.changed]

    def add(eid: int, diag: Diagnostic) -> None:
        extra.setdefault(eid, []).append(diag)

    # --- per row ---
    for r in changed:
        e = snapshot.entries[r.entry_id]
        d = snapshot.dirs[e.dir_id]
        v = d.volume
        if not v.allowlisted:
            add(e.id, _err("FS_NOT_SUPPORTED", f"{v.refusal} (details: batch-name-edit-cli fs-check "
                                               f"{os.fsdecode(d.path)})"))
        if v.read_only:
            add(e.id, _err("READ_ONLY_FS", "the drive is mounted read-only (EROFS)"))
        if not d.writable:
            add(e.id, _err("DIR_NOT_WRITABLE", "you cannot change names in this folder (EACCES)"))
        if d.immutable or d.append_only:
            add(e.id, _err("DIR_IMMUTABLE", "the folder is marked immutable or append-only (EPERM)"))
        if (d.mode & stat.S_ISVTX) and euid != 0 and e.uid != euid and d.uid != euid:
            add(e.id, _err("STICKY_NOT_OWNER", "in this shared folder only the owner may rename the item (EPERM)"))
        if e.kind is Kind.OTHER:
            add(e.id, _err("UNSUPPORTED_TYPE", "special files (sockets, pipes, devices) are never renamed"))
        if e.is_mountpoint:
            add(e.id, _err("IS_MOUNTPOINT", "this folder is a mount point and cannot be renamed (EBUSY)"))
        elif e.has_mount_below:
            add(e.id, _ack("MOUNT_BELOW", "a drive is mounted inside this folder; its path will change"))
        if e.immutable or e.append_only:
            add(e.id, _err("ITEM_IMMUTABLE", "the item is marked immutable or append-only (EPERM)"))
        for dg in name_diagnostics(e.name, r.new_bytes, d, opts.windows_safe):
            add(e.id, dg)
        old_stem, old_ext = split_name(e.text, e.kind is Kind.DIR)
        _, new_ext = split_name(r.new_text, e.kind is Kind.DIR)
        if old_ext != new_ext:
            add(e.id, _info("EXT_CHANGED", "the extension changes" if new_ext else "the extension is removed"))
        is_dir = e.kind is Kind.DIR
        for name in (e.name, r.new_bytes):
            for p in prot.check_in_dir(d.path, name, is_dir):
                sev = p.severity
                if sev == "ERROR" and p.overridable and opts.allow_protected:
                    sev = "ACK"
                add(e.id, Diagnostic(sev, p.code, f"{os.fsdecode(os.path.join(d.path, name))}: {p.message}"))

    # --- collisions, per directory ---
    by_dir: dict[int, list[PreviewRow]] = {}
    for r in changed:
        by_dir.setdefault(snapshot.entries[r.entry_id].dir_id, []).append(r)
    for dir_id, rows in by_dir.items():
        d = snapshot.dirs[dir_id]
        rule = d.key_rule
        vacated = {snapshot.entries[r.entry_id].name for r in rows}
        existing = _keys(d, rule)
        targets: dict = {}
        for r in rows:
            targets.setdefault(name_key(r.new_bytes, rule), []).append(r.entry_id)
        if rule is not CaseRule.SENSITIVE:
            # Two current names that this folder keeps apart but our (broader) key cannot tell
            # apart, e.g. on NTFS under Linux: renaming both in one batch is ambiguous.
            olds: dict = {}
            for r in rows:
                olds.setdefault(name_key(snapshot.entries[r.entry_id].name, rule), []).append(r.entry_id)
            for ids in olds.values():
                if len(ids) > 1:
                    for i in ids:
                        others = [o for o in ids if o != i]
                        add(i, _err("AMBIGUOUS_OLD_NAMES",
                                    "this folder has names that differ only by upper/lower case or accent "
                                    f"encoding ({', '.join(repr(snapshot.entries[o].text) for o in others[:3])}); "
                                    "rename them in separate batches", others))
        for r in rows:
            k = name_key(r.new_bytes, rule)
            holders = [n for n in _names(existing, k) if n not in vacated]
            if holders:
                add(r.entry_id, _err("TARGET_EXISTS", f"{os.fsdecode(holders[0])!r} already exists in this "
                                                      "folder and is not being renamed"))
            others = [i for i in targets[k] if i != r.entry_id]
            if others:
                names = ", ".join(repr(snapshot.entries[i].text) for i in others[:3])
                add(r.entry_id, _err("DUPLICATE_IN_BATCH", f"would get the same name as {names}", others))
        if d.case_rule is CaseRule.SENSITIVE and rule is CaseRule.SENSITIVE:
            broad = _broad(d)
            tb: dict = {}
            for r in rows:
                tb.setdefault(broad_key(r.new_text), []).append(r)
            for r in rows:
                bk = broad_key(r.new_text)
                look = [n for n in _names(broad, bk) if n not in vacated and n != r.new_bytes]
                look += [snapshot.entries[o.entry_id].name for o in tb[bk] if o.new_bytes != r.new_bytes]
                if look:
                    add(r.entry_id, _ack("NAME_LOOKALIKE", f"differs from {os.fsdecode(look[0])!r} only by "
                                                           "upper/lower case or accents encoding"))

    # --- symlinks that will break ---
    moved = {snapshot.path_of(snapshot.entries[r.entry_id]): r.entry_id for r in changed}
    if moved:
        for e in snapshot.entries:
            if e.kind is not Kind.SYMLINK or e.link_target is None:
                continue
            base = snapshot.dirs[e.dir_id].path
            tgt = os.path.normpath(e.link_target if e.link_target.startswith(b"/") else os.path.join(base, e.link_target))
            p = tgt
            while True:
                if p in moved:
                    add(moved[p], _info("LINK_WILL_BREAK", f"the link {e.text!r} points here and will break", (e.id,)))
                    break
                parent = os.path.dirname(p)
                if parent == p:
                    break
                p = parent

    # --- batch level ---
    if not changed:
        batch.append(_info("NOTHING_TO_DO", "no name changes"))
    n_dirs = sum(1 for r in changed if snapshot.entries[r.entry_id].kind is Kind.DIR)
    if n_dirs and n_dirs != len(changed):
        batch.append(_ack("MIXED_FILES_FOLDERS",
                          f"both files and folders will be renamed: {_count(len(changed) - n_dirs, 'file')} "
                          f"and {_count(n_dirs, 'folder')}"))
    seen_vol = set()
    for r in changed:
        v = snapshot.dirs[snapshot.entries[r.entry_id].dir_id].volume
        if v.mnt_id in seen_vol:
            continue
        seen_vol.add(v.mnt_id)
        if v.allowlisted and not v.journaled:
            batch.append(_ack("FS_NOT_JOURNALED", f"{os.fsdecode(v.mountpoint)} ({v.fstype}): a power cut or "
                                                  "unplugging during the rename can damage this kind of drive; "
                                                  "wait for it to finish"))
        if v.allowlisted and v.identity.value == "WEAK":
            batch.append(_info("WEAK_IDENTITY", f"{os.fsdecode(v.mountpoint)} ({v.fstype}): files are matched "
                                                "by name, size and date here"))

    rows = tuple(r if r.entry_id not in extra else replace(r, diagnostics=r.diagnostics + tuple(extra[r.entry_id]))
                 for r in preview.rows)
    return replace(preview, rows=rows, diagnostics=preview.diagnostics + tuple(batch), validated=True)


def required_acks(preview: Preview) -> set[str]:
    codes = {d.code for d in preview.diagnostics if d.severity == "ACK"}
    for r in preview.rows:
        if r.changed:
            codes |= {d.code for d in r.diagnostics if d.severity == "ACK"}
    return codes

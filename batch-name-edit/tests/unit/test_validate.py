"""One test per row of PLAN §5.2 (and the §5.12 integration)."""
import dataclasses
import os

import pytest

from batch_name_edit.engine.model import CaseRule, IdentityStrength, Kind, NameRules, Recipe, Step
from batch_name_edit.engine.pipeline import evaluate
from batch_name_edit.engine.protected import ProtectedPaths
from batch_name_edit.engine.validate import ValidateOptions, required_acks, validate
from helpers import VOL, ctx, snapshot

PROT = ProtectedPaths(home=b"/home/u", user=b"u", app=(b"/home/u/.local/state/batch-name-edit",))


def vp(names, *steps, select=None, dir_over=None, vol_over=None, dirpath=b"/data/x", opts=None, extra=None,
       case_rule=CaseRule.SENSITIVE, context=None):
    snap = snapshot((dirpath, list(names)), case_rule=case_rule, extra_listing={dirpath: extra or []})
    if dir_over or vol_over:
        d = snap.dirs[0]
        vol = dataclasses.replace(VOL, **(vol_over or {}))
        d2 = dataclasses.replace(d, volume=vol, **(dir_over or {}))
        snap = dataclasses.replace(snap, dirs=(d2,))
    sel = tuple(range(len(snap.entries))) if select is None else tuple(select)
    rec = Recipe(tuple(Step(k, True, p) for k, p in steps))
    pv = evaluate(snap, rec, context or ctx(), sel)
    o = opts or ValidateOptions(protected=PROT, euid=1000)
    return snap, validate(snap, pv, o)


def codes(pv, i=0, sev=None):
    return {d.code for d in pv.rows[i].diagnostics if sev is None or d.severity == sev}


def batch_codes(pv, sev=None):
    return {d.code for d in pv.diagnostics if sev is None or d.severity == sev}


FIXED = lambda t: ("name", {"mode": "fixed", "text": t})  # noqa: E731
RE = lambda p, r: ("regex", {"pattern": p, "replacement": r, "include_ext": True})  # noqa: E731


def test_fs_not_allowlisted():
    _, pv = vp(["a.txt"], FIXED("b"), vol_over={"allowlisted": False, "refusal": "NFS is not supported"})
    assert "FS_NOT_SUPPORTED" in codes(pv, sev="ERROR")
    assert "fs-check" in [d.message for d in pv.rows[0].diagnostics if d.code == "FS_NOT_SUPPORTED"][0]


def test_two_batch_items_same_key_mark_each_other():
    snap, pv = vp(["a.txt", "b.txt", "c.txt"], FIXED("same"), select=[0, 1])
    d0 = [d for d in pv.rows[0].diagnostics if d.code == "DUPLICATE_IN_BATCH"][0]
    d1 = [d for d in pv.rows[1].diagnostics if d.code == "DUPLICATE_IN_BATCH"][0]
    assert d0.related == (1,) and d1.related == (0,) and d0.severity == "ERROR"


def test_duplicate_on_insensitive_directory_by_key():
    _, pv = vp(["a.txt", "b.txt"], ("replace", {"rows": [{"find": "a", "with": "X"}, {"find": "b", "with": "x"}]}),
               case_rule=CaseRule.INSENSITIVE)
    assert "DUPLICATE_IN_BATCH" in codes(pv, 0) and "DUPLICATE_IN_BATCH" in codes(pv, 1)


@pytest.mark.parametrize("how", ["unlisted", "unselected", "unchanged"])
def test_target_equals_entry_that_stays(how):
    if how == "unlisted":
        _, pv = vp(["a.txt"], FIXED("b"), extra=[b"b.txt"])
    elif how == "unselected":
        _, pv = vp(["a.txt", "b.txt"], FIXED("b"), select=[0])
    else:  # b.txt is selected but its new name equals its old one
        _, pv = vp(["a.txt", "b.txt"], ("replace", {"rows": [{"find": "a", "with": "b"}]}))
    assert "TARGET_EXISTS" in codes(pv, 0, "ERROR")


def test_target_equals_old_key_of_item_renamed_away_is_ok():
    _, pv = vp(["a", "b"], ("replace", {"rows": [{"find": "b", "with": "c"}, {"find": "a", "with": "b"}]}))
    assert [r.new_text for r in pv.rows] == ["b", "c"] and not pv.has_errors


@pytest.mark.parametrize("old,new", [("photo.JPG", "photo.jpg"), ("café", "café")])
def test_same_key_different_bytes_ok_on_folding_dir(old, new):
    _, pv = vp([old], FIXED(new) if "." not in old else ("extension", {"mode": "lower"}),
               case_rule=CaseRule.INSENSITIVE)
    assert pv.rows[0].changed and not pv.has_errors


def test_empty_dot_dotdot():
    _, pv = vp(["abc"], ("name", {"mode": "remove"}))
    assert codes(pv, sev="ERROR") == {"NAME_EMPTY"}
    for t in (".", ".."):
        _, pv = vp(["abc"], FIXED(t))
        assert codes(pv, sev="ERROR") == {"NAME_DOT"}


@pytest.mark.parametrize("rep", ["a/b", "a\x00b"])
def test_slash_or_nul(rep):
    _, pv = vp(["abc"], ("regex", {"pattern": "abc", "replacement": rep}))
    assert "NAME_BAD_CHAR" in codes(pv, sev="ERROR")


def test_not_encodable():
    _, pv = vp(["abc"], ("translate", {"table": [{"from": "a", "to": "\ud800"}]}))
    assert "NAME_NOT_ENCODABLE" in codes(pv, sev="ERROR")


def test_name_max_in_bytes():
    _, pv = vp(["a" * 200], ("add", {"suffix": "é" * 31}))   # 200 + 62 = 262 bytes
    msg = [d.message for d in pv.rows[0].diagnostics if d.code == "NAME_TOO_LONG"][0]
    assert "262 / 255 bytes" in msg


@pytest.mark.parametrize("new", ["a:b", "a?b", 'a"b', "a|b", "a\\b", "a*b", "a<<b", "a>b", "a\x01b", "a.", "a "])
def test_windows_rules_directory(new):
    _, pv = vp(["x"], FIXED(new), dir_over={"name_rules": NameRules.WINDOWS})
    assert "NAME_WINDOWS_INVALID" in codes(pv, sev="ERROR")


def test_windows_utf16_length():
    _, pv = vp(["x"], FIXED("😀" * 128), dir_over={"name_rules": NameRules.WINDOWS, "name_max": 1530})
    assert "NAME_TOO_LONG" in codes(pv, sev="ERROR")
    _, pv = vp(["x"], FIXED("é" * 255), dir_over={"name_rules": NameRules.WINDOWS, "name_max": 1530})
    assert not pv.has_errors


@pytest.mark.parametrize("new", ["CON", "nul.txt", "com1", "Lpt9.log", "AUX .x"])
def test_windows_reserved_names_ack(new):
    _, pv = vp(["x"], ("regex", {"pattern": ".*", "replacement": new, "mode": "whole", "include_ext": True}),
               dir_over={"name_rules": NameRules.WINDOWS})
    assert "NAME_WINDOWS_RESERVED" in codes(pv, sev="ACK")


def test_windows_safe_option_applies_everywhere():
    o = ValidateOptions(windows_safe=True, protected=PROT, euid=1000)
    _, pv = vp(["x"], FIXED("a:b"), opts=o)
    assert "NAME_WINDOWS_INVALID" in codes(pv, sev="ERROR")
    _, pv = vp(["x"], FIXED("a:b"))
    assert not pv.has_errors


def test_hidden_visible():
    _, pv = vp(["two.txt"], ("name", {"mode": "remove"}))     # research 02 §2.6: becomes ".txt"
    assert pv.rows[0].new_text == ".txt" and "BECOMES_HIDDEN" in codes(pv, sev="ACK")
    _, pv = vp([".x"], ("remove", {"leading_dots": True}))
    assert "BECOMES_VISIBLE" in codes(pv, sev="ACK")


@pytest.mark.parametrize("new,code", [(" a", "NAME_WHITESPACE"), ("a ", "NAME_WHITESPACE"),
                                      ("a\x07", "NAME_CONTROL"), ("a\nb", "NAME_NEWLINE"),
                                      ("-rf", "NAME_LEADING_DASH"), ("a‮b", "NAME_BIDI"),
                                      ("a⁧b", "NAME_BIDI")])
def test_ack_name_rows(new, code):
    _, pv = vp(["x"], FIXED(new))
    assert code in codes(pv, sev="ACK") and not pv.has_errors


def test_lookalike_on_sensitive_directory():
    _, pv = vp(["x", "Photo"], FIXED("photo"), select=[0])
    assert "NAME_LOOKALIKE" in codes(pv, sev="ACK")
    _, pv = vp(["x", "café"], FIXED("café"), select=[0])
    assert "NAME_LOOKALIKE" in codes(pv, sev="ACK")
    _, pv = vp(["x", "Other"], FIXED("photo"), select=[0])
    assert "NAME_LOOKALIKE" not in codes(pv)


def test_files_and_folders_together():
    _, pv = vp(["a", ("d", Kind.DIR)], ("add", {"suffix": "_R"}))
    d = [d for d in pv.diagnostics if d.code == "MIXED_FILES_FOLDERS"][0]
    assert d.severity == "ACK" and d.message == "both files and folders will be renamed: 1 file and 1 folder"


def test_non_journaling_and_weak():
    _, pv = vp(["a"], FIXED("b"), vol_over={"journaled": False, "identity": IdentityStrength.WEAK, "fstype": "vfat"})
    assert "FS_NOT_JOURNALED" in batch_codes(pv, "ACK") and "WEAK_IDENTITY" in batch_codes(pv, "INFO")


def test_extension_changed_info():
    _, pv = vp(["a.txt"], ("extension", {"mode": "remove"}))
    assert "EXT_CHANGED" in codes(pv, sev="INFO")


def test_full_path_over_4095():
    deep = b"/data/" + b"/".join([b"d" * 200] * 20)
    _, pv = vp(["a"], FIXED("b" * 100), dirpath=deep)
    assert "PATH_LONG" in codes(pv, sev="ACK")


def test_mount_point_and_mount_below():
    _, pv = vp([("m", Kind.DIR, {"is_mountpoint": True})], FIXED("n"))
    assert "IS_MOUNTPOINT" in codes(pv, sev="ERROR")
    _, pv = vp([("m", Kind.DIR, {"has_mount_below": True})], FIXED("n"))
    assert "MOUNT_BELOW" in codes(pv, sev="ACK")


@pytest.mark.parametrize("over,code", [
    ({"writable": False}, "DIR_NOT_WRITABLE"),
    ({"immutable": True}, "DIR_IMMUTABLE"),
    ({"append_only": True}, "DIR_IMMUTABLE"),
    ({"mode": 0o41777, "uid": 0}, "STICKY_NOT_OWNER"),
])
def test_directory_permissions(over, code):
    _, pv = vp([("a", Kind.FILE, {"uid": 0})], FIXED("b"), dir_over=over)
    assert code in codes(pv, sev="ERROR")


def test_sticky_ok_when_owner():
    _, pv = vp([("a", Kind.FILE, {"uid": 1000})], FIXED("b"), dir_over={"mode": 0o41777, "uid": 0})
    assert "STICKY_NOT_OWNER" not in codes(pv)


def test_read_only_mount_and_immutable_item():
    _, pv = vp(["a"], FIXED("b"), vol_over={"read_only": True})
    assert "READ_ONLY_FS" in codes(pv, sev="ERROR")
    _, pv = vp([("a", Kind.FILE, {"immutable": True})], FIXED("b"))
    assert "ITEM_IMMUTABLE" in codes(pv, sev="ERROR")
    _, pv = vp([("a", Kind.FILE, {"append_only": True})], FIXED("b"))
    assert "ITEM_IMMUTABLE" in codes(pv, sev="ERROR")


def test_protected_source_and_result_paths():
    _, pv = vp(["config"], FIXED("x"), dirpath=b"/home/u/.config")
    assert "PROTECTED_HOME_DOTDIR" in codes(pv, sev="ERROR")
    _, pv = vp(["notgit"], FIXED(".git"), dirpath=b"/home/u/code", dir_over={})
    assert "PROTECTED_VCS" in codes(pv, sev="ERROR")       # renaming *to* .git
    _, pv = vp([("d", Kind.DIR)], FIXED(".ssh"), dirpath=b"/home/u")
    assert "PROTECTED_HOME_DOTDIR" in codes(pv, sev="ERROR")
    _, pv = vp(["bashrc"], FIXED(".bashrc"), dirpath=b"/home/u")
    assert "HOME_DOTFILE" in codes(pv, sev="ACK")


def test_allow_protected_turns_overridable_errors_into_acks_but_never_app_state():
    o = ValidateOptions(allow_protected=True, protected=PROT, euid=1000)
    _, pv = vp(["f"], FIXED("g"), dirpath=b"/etc/x", opts=o)
    assert "PROTECTED_SYSTEM" in codes(pv, sev="ACK") and not pv.has_errors
    _, pv = vp(["j"], FIXED("k"), dirpath=b"/home/u/.local/state/batch-name-edit/journal", opts=o)
    assert "PROTECTED_APP_STATE" in codes(pv, sev="ERROR")


def test_unsupported_type():
    _, pv = vp([("fifo", Kind.OTHER)], FIXED("x"))
    assert "UNSUPPORTED_TYPE" in codes(pv, sev="ERROR")


def test_symlink_that_will_break():
    names = ["target.txt", ("link", Kind.SYMLINK, {"link_target": b"target.txt"}),
             ("dirlink", Kind.SYMLINK, {"link_target": b"/data/x/sub/inner"}), ("sub", Kind.DIR)]
    _, pv = vp(names, FIXED("moved"), select=[0])
    d = [d for d in pv.rows[0].diagnostics if d.code == "LINK_WILL_BREAK"][0]
    assert d.severity == "INFO" and d.related == (1,)
    _, pv = vp(names, FIXED("moved"), select=[3])
    assert "LINK_WILL_BREAK" in codes(pv)


def test_unchanged_rows_get_no_name_diagnostics_and_nothing_to_do():
    _, pv = vp(["-x", " y"], ("case", {"mode": "same"}))
    assert not any(r.diagnostics for r in pv.rows) and "NOTHING_TO_DO" in batch_codes(pv)


def test_required_acks_collects_codes():
    _, pv = vp(["a", ("d", Kind.DIR)], ("add", {"prefix": "-"}))
    assert required_acks(pv) == {"NAME_LEADING_DASH", "MIXED_FILES_FOLDERS"}


def test_validate_reads_no_disk(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("validation touched the disk")
    for fn in ("lstat", "stat", "open", "listdir", "scandir"):
        monkeypatch.setattr(os, fn, boom)
    _, pv = vp(["a", "b"], FIXED("c"), dirpath=b"/home/u/x")
    assert pv.validated


def test_ambiguous_old_names_on_folding_key_directory():
    # NTFS under Linux keeps a and A apart, but WINDOWS rules force the broad key
    _, pv = vp(["a", "A"], ("add", {"suffix": "1"}), dir_over={"name_rules": NameRules.WINDOWS,
                                                              "key_rule": CaseRule.INSENSITIVE})
    assert "AMBIGUOUS_OLD_NAMES" in codes(pv, 0, "ERROR") and "AMBIGUOUS_OLD_NAMES" in codes(pv, 1, "ERROR")
    _, pv = vp(["a", "A"], ("add", {"suffix": "1"}), select=[0], dir_over={"key_rule": CaseRule.INSENSITIVE})
    assert "AMBIGUOUS_OLD_NAMES" not in codes(pv, 0)


def test_control_and_bidi_patterns_match_the_unicode_definitions_for_every_code_point():
    import unicodedata
    from batch_name_edit.engine.validate import _BIDI_RE, _CONTROL_RE, BIDI
    for c in map(chr, range(0x110000)):
        assert (unicodedata.category(c) == "Cc" and c not in "\n\r") == bool(_CONTROL_RE.search(c)), hex(ord(c))
        assert (c in BIDI) == bool(_BIDI_RE.search(c)), hex(ord(c))

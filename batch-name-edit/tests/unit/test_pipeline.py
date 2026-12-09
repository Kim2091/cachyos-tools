import os

import pytest

from batch_name_edit.engine import pairs, presets
from batch_name_edit.engine.model import CaseRule, Kind, Recipe, Step
from batch_name_edit.engine.pipeline import evaluate
from helpers import ctx, preview, run, snapshot

DUP = ("dupsuffix", {})


# --- duplicate suffix (step 15) ----------------------------------------------------------------

def test_dup_suffix_batch_collision_first_keeps():
    out = run(["a.txt", "b.txt", "c.txt"], ("name", {"mode": "fixed", "text": "x"}), DUP)
    assert out == ["x.txt", "x_1.txt", "x_2.txt"]


def test_dup_suffix_number_all():
    out = run(["a.txt", "b.txt"], ("name", {"mode": "fixed", "text": "x"}), ("dupsuffix", {"number_all": True}))
    assert out == ["x_1.txt", "x_2.txt"]


def test_dup_suffix_respects_unselected_and_unlisted_names():
    # x.txt is listed but not selected; x_1.txt exists in the folder but is not even listed
    snap = snapshot((b"/d", ["a.txt", "x.txt"]), extra_listing={b"/d": ["x_1.txt"]})
    rec = Recipe((Step("name", True, {"mode": "fixed", "text": "x"}), Step("dupsuffix", True, {})))
    pv = evaluate(snap, rec, ctx(), (0,))
    assert pv.rows[0].new_text == "x_2.txt" and pv.rows[0].adjusted


def test_dup_suffix_never_takes_a_later_rows_ordinary_target():
    # row 0 and row 1 collide on "x"; row 2 wants "x_1" itself: generated names must avoid it
    names = ["a.txt", "b.txt", "c.txt"]
    step = ("regex", {"pattern": "^(a|b)$", "replacement": "x"})
    step2 = ("replace", {"rows": [{"find": "c", "with": "x_1"}]})
    assert run(names, step, step2, DUP) == ["x.txt", "x_2.txt", "x_1.txt"]


def test_dup_suffix_vacated_name_can_be_reused():
    # b -> a while a -> z: a's old name is vacated, so b keeps "a"
    snap = snapshot((b"/d", ["a", "b"]))
    rec = Recipe((Step("regex", True, {"pattern": "^a$", "replacement": "z"}),
                  Step("replace", True, {"rows": [{"find": "b", "with": "a"}]}),
                  Step("dupsuffix", True, {})))
    pv = evaluate(snap, rec, ctx(), (0, 1))
    assert [r.new_text for r in pv.rows] == ["z", "a"] and not any(r.adjusted for r in pv.rows)


def test_dup_suffix_case_insensitive_directory():
    out = run(["a.txt", "B.txt"], ("regex", {"pattern": ".*", "replacement": "X", "mode": "whole"}),
              ("case", {"mode": "same"}), DUP, case_rule=CaseRule.INSENSITIVE)
    assert out == ["X.txt", "X_1.txt"]
    out = run(["a.txt", "B.txt"], ("regex", {"pattern": "^a$", "replacement": "b"}), DUP,
              case_rule=CaseRule.INSENSITIVE)
    assert out == ["b_1.txt", "B.txt"]


def test_dup_suffix_per_directory():
    snap = snapshot((b"/d1", ["a"]), (b"/d2", ["b"]))
    rec = Recipe((Step("name", True, {"mode": "fixed", "text": "x"}), Step("dupsuffix", True, {})))
    assert [r.new_text for r in evaluate(snap, rec, ctx(), (0, 1)).rows] == ["x", "x"]


def test_dup_suffix_format_validation():
    for f in ("{name}", "{n}", "{name}/{n}", "{name}{n}{n}"):
        _, pv = preview(["a"], ("dupsuffix", {"format": f}))
        assert pv.has_errors, f
    assert run(["a", "b"], ("name", {"mode": "fixed", "text": "x"}),
               ("dupsuffix", {"format": "{name} ({n})"})) == ["x", "x (1)"]


def test_without_dup_suffix_collisions_stay_for_validation():
    assert run(["a", "b"], ("name", {"mode": "fixed", "text": "x"})) == ["x", "x"]


# --- pairs -------------------------------------------------------------------------------------

def test_pairs_override_steps_but_not_dup_suffix(tmp_path):
    snap = snapshot((b"/d", ["a.txt", "b.txt", "c.txt"]))
    c = ctx(pairs={b"/d/a.txt": b"one.txt", b"/d/b.txt": b"c.txt"})
    rec = Recipe((Step("case", True, {"mode": "upper"}), Step("dupsuffix", True, {})))
    pv = evaluate(snap, rec, c, (0, 1, 2))
    assert [r.new_text for r in pv.rows] == ["one.txt", "c.txt", "C.txt"]
    pv = evaluate(snap, rec, c, (0, 1))
    assert [r.new_text for r in pv.rows] == ["one.txt", "c_1.txt"]  # c.txt stays (unselected)


def test_parse_pairs_formats(tmp_path):
    base = os.fsencode(str(tmp_path))
    rb = os.path.realpath(base)
    exp = {rb + b"/a.txt": b"b.txt", b"/abs/x": b"y, z"}
    assert pairs.parse_pairs(b'\xef\xbb\xbfa.txt,b.txt\r\n/abs/x,"y, z"\r\n', base) == exp
    assert pairs.parse_pairs("a.txt|b.txt\n/abs/x|y, z\n".encode(), base) == exp
    assert pairs.parse_pairs("a.txt\tb.txt\n\n/abs/x\ty, z".encode(), base) == exp


@pytest.mark.parametrize("data", [
    b"a,b\na,c\n", b"a,\n", b"a,b/c\n", b"sub/a,b\n", b"a,b,c\n", b"\xff,b\n", b"", b".,x\n",
    b'"a,b\n',
])
def test_parse_pairs_rejects_whole_import(tmp_path, data):
    with pytest.raises(pairs.PairsError):
        pairs.parse_pairs(data, os.fsencode(str(tmp_path)))


def test_match_pairs_reports_unmatched():
    snap = snapshot((b"/d", ["a", "b"]))
    m, u = pairs.match_pairs({b"/d/a": b"x", b"/d/zz": b"y"}, snap)
    assert m == [0] and u == [b"/d/zz"]


def test_bind_lines_binds_visible_order_now():
    snap = snapshot((b"/d", ["a", "b", "c"]))
    p = pairs.bind_lines("one\ntwo\n", snap, (2, 0))
    assert p == {b"/d/c": b"one", b"/d/a": b"two"}
    for bad in ("one\n", "one\n\n", "one\ntw/o", "a\nb\nc"):
        with pytest.raises(pairs.PairsError):
            pairs.bind_lines(bad, snap, (2, 0))
    assert pairs.bind_lines("x\r\ny\r\n", snap, (0, 1)) == {b"/d/a": b"x", b"/d/b": b"y"}


# --- P10: preview is a function of its inputs ----------------------------------------------------

def test_preview_id_and_rows_depend_only_on_inputs():
    snap = snapshot((b"/d", ["a.txt", "b.txt"]))
    rec = Recipe((Step("add", True, {"suffix": "_<rand:4>_<now:%S>"}), Step("numbering", True, {"mode": "prefix"})))
    p1 = evaluate(snap, rec, ctx(), (1, 0))
    p2 = evaluate(snap, rec, ctx(), (1, 0))
    assert p1 == p2
    assert evaluate(snap, rec, ctx(), (0, 1)).preview_id != p1.preview_id
    assert evaluate(snap, rec, ctx(now_ns=1), (1, 0)).preview_id != p1.preview_id


def test_selection_must_be_valid():
    snap = snapshot((b"/d", ["a"]))
    for sel in ((0, 0), (5,), (-1,)):
        with pytest.raises(ValueError):
            evaluate(snap, Recipe(), ctx(), sel)


def test_unselected_rows_not_evaluated():
    snap = snapshot((b"/d", ["a", "b"]))
    pv = evaluate(snap, Recipe((Step("case", True, {"mode": "upper"}),)), ctx(), (1,))
    assert [r.entry_id for r in pv.rows] == [1]


# --- presets (P7 basics; Hypothesis round-trip in tests/property) --------------------------------

def test_preset_strict_loader():
    good = presets.dumps(Recipe((Step("case", True, {"mode": "upper"}),), {"tar_extension": False}))
    assert presets.loads(good).steps[0].params == {"mode": "upper"}
    bad = [
        '{"schema": 2, "options": {}, "steps": []}',
        '{"schema": 1, "options": {}, "steps": [], "folder": "/x"}',
        '{"schema": 1, "options": {"zzz": true}, "steps": []}',
        '{"schema": 1, "options": {}, "steps": [{"kind": "nope", "enabled": true, "params": {}}]}',
        '{"schema": 1, "options": {}, "steps": [{"kind": "case", "enabled": true, "params": {"x": 1}}]}',
        '{"schema": 1, "options": {}, "steps": [{"kind": "case", "enabled": true, "params": {"mode": "bogus"}}]}',
        '{"schema": 1, "options": {}, "steps": [{"kind": "case", "enabled": 1, "params": {}}]}',
        'not json',
    ]
    for b in bad:
        with pytest.raises(presets.PresetError):
            presets.loads(b)


def test_preset_files(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    r = Recipe((Step("add", True, {"prefix": "x"}),))
    p = presets.save("My preset", r)
    assert p.startswith(os.fsencode(str(tmp_path)) + b"/batch-name-edit/presets/")
    assert os.stat(p).st_mode & 0o777 == 0o600
    assert presets.list_presets() == ["My preset"] and presets.load("My preset") == r
    with pytest.raises(presets.PresetError):
        presets.save("My preset", r)
    r2 = Recipe((Step("add", True, {"prefix": "y"}),))
    presets.save("My preset", r2, overwrite=True)
    assert presets.load("My preset") == r2
    for bad in ("", ".hidden", "a/b", "x" * 101, "a\0b"):
        with pytest.raises(presets.PresetError):
            presets.save(bad, r)


def test_preset_refuses_symlink(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    d = tmp_path / "batch-name-edit" / "presets"
    d.mkdir(parents=True)
    (tmp_path / "victim").write_text("keep")
    os.symlink(tmp_path / "victim", d / "evil.json")
    with pytest.raises(OSError):
        presets.save("evil", Recipe(), overwrite=True)
    assert (tmp_path / "victim").read_text() == "keep"


def test_folder_rows_and_kinds():
    assert run([("dir.d", Kind.DIR), "f.d"], ("case", {"mode": "upper"})) == ["DIR.D", "F.d"]

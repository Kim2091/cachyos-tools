"""Planner (PLAN §5.4) and the research experiments (research 02 §2.1-2.6, 2.10, 2.11)."""
import os

import pytest

from batch_name_edit.engine import fakefs, planner
from batch_name_edit.engine.fsinfo import broad_key
from batch_name_edit.engine.model import CaseRule, Kind, Recipe, Step
from batch_name_edit.engine.pipeline import evaluate
from batch_name_edit.engine.planner import DIRECT, FROM_TEMP, TO_TEMP, Move, PlanError, build_plan
from batch_name_edit.engine.protected import ProtectedPaths
from batch_name_edit.engine.validate import ValidateOptions, required_acks, validate
from helpers import ctx

PROT = ProtectedPaths(home=b"/home/u", user=b"u", app=(b"/nonexistent-app",))
OPTS = ValidateOptions(protected=PROT, euid=os.getuid())


def fs_with(files, fold=None, weak=False, strip=False, root=b"/t"):
    fs = fakefs.FakeFS(fold=fold, weak=weak, strip_trailing_dot=strip)
    fs.make_dirs(root)
    for f in files:
        p = root + b"/" + (f if isinstance(f, bytes) else f.encode())
        if p.endswith(b"/"):
            fs.make_dirs(p.rstrip(b"/"))
        else:
            fs.make_dirs(os.path.dirname(p))
            fs.make_file(p, content=p)   # content = original path: tells us where each file went
    fs.sync_all()
    return fs


def plan_for(fs, steps=(), pairs=None, select=None, acks=None, root=b"/t", recursive=True, options=None):
    snap = fakefs.snapshot_of(fs, root, recursive=recursive)
    rec = Recipe(tuple(Step(k, True, p) for k, p in steps), options or {})
    sel = tuple(range(len(snap.entries))) if select is None else tuple(select)
    c = ctx(pairs={root + b"/" + k.encode(): v.encode() for k, v in (pairs or {}).items()})
    pv = validate(snap, evaluate(snap, rec, c, sel), OPTS)
    return snap, pv


def execute_on(fs, plan):
    """Run the plan's steps directly against FakeFS (the executor proper is M4)."""
    for s in plan.steps:
        d = next(x for x in plan.dirs if x.d == s.d)
        fd = fs.open_dir(d.path)
        try:
            fs.rename_noreplace(fd, s.from_, s.to)
        finally:
            fs.close(fd)


def contents(fs, root=b"/t"):
    return {p[len(root) + 1:]: c for p, (k, _, c) in fs.tree(root).items() if k == "file"}


def kinds(plan):
    return [s.kind for s in plan.steps]


# --- order_dir unit cases ----------------------------------------------------------------------

def _order(pairs, rule=CaseRule.SENSITIVE, listing=()):
    from batch_name_edit.engine.fsinfo import name_key
    moves = [Move(i, 0, a, b) for i, (a, b) in enumerate(pairs)]
    key = lambda n: name_key(n, rule)  # noqa: E731
    seq = iter(range(1, 100))
    return planner.order_dir(moves, key, {key(n) for n in listing}, "abcdef12-0000", lambda: next(seq))


def test_path_runs_from_free_end():
    out = _order([(b"1", b"2"), (b"2", b"3"), (b"3", b"4")])
    assert [(a, b, k) for _, a, b, k, _ in out] == [(b"3", b"4", DIRECT), (b"2", b"3", DIRECT), (b"1", b"2", DIRECT)]


def test_cycle_uses_one_temp_first_member_in_visible_order():
    out = _order([(b"a", b"b"), (b"b", b"c"), (b"c", b"a")])
    t = b"batch-name-edit-tmp-abcdef12-1"
    assert [(a, b, k) for _, a, b, k, _ in out] == [
        (b"a", t, TO_TEMP), (b"c", b"a", DIRECT), (b"b", b"c", DIRECT), (t, b"b", FROM_TEMP)]
    assert all(c for *_, c in out)


def test_self_cycle_same_key():
    out = _order([(b"Photo.JPG", b"photo.jpg")], rule=CaseRule.INSENSITIVE)
    assert [k for _, _, _, k, _ in out] == [TO_TEMP, FROM_TEMP]
    out = _order([(b"Photo.JPG", b"photo.jpg")], rule=CaseRule.SENSITIVE)
    assert [k for _, _, _, k, _ in out] == [DIRECT]


def test_mixed_paths_and_two_cycles_one_temp_at_a_time():
    out = _order([(b"x", b"y"), (b"y", b"x"), (b"p", b"q"), (b"q", b"r"), (b"m", b"n"), (b"n", b"m")])
    temps_alive = 0
    worst = 0
    for _, a, b, k, _ in out:
        temps_alive += (k == TO_TEMP) - (k == FROM_TEMP)
        worst = max(worst, temps_alive)
    assert worst == 1


def test_temp_name_clash_gets_deterministic_suffix():
    out = _order([(b"a", b"b"), (b"b", b"a")], listing=[b"batch-name-edit-tmp-abcdef12-1", b"a", b"b"])
    assert out[0][2] == b"batch-name-edit-tmp-abcdef12-1-b"
    out = _order([(b"a", b"b"), (b"b", b"a")], rule=CaseRule.INSENSITIVE,
                 listing=[b"BATCH-NAME-EDIT-TMP-ABCDEF12-1", b"batch-name-edit-tmp-abcdef12-1-B"])
    assert out[0][2] == b"batch-name-edit-tmp-abcdef12-1-c"


def test_temp_name_shape():
    t = planner.temp_name("0123abcd-ffff", 7, lambda n: False)
    assert t == b"batch-name-edit-tmp-0123abcd-7" and not t.startswith(b".") and b"." not in t


# --- build_plan gatekeeping (P2 basics) ----------------------------------------------------------

def test_plan_cannot_be_constructed_directly():
    with pytest.raises(TypeError):
        planner.OperationPlan("b", "rename", None, None, (), (), (), (), False, "h")


def test_build_plan_refuses_errors_unvalidated_and_unacked():
    fs = fs_with(["a.txt", "b.txt"])
    snap, pv = plan_for(fs, [("name", {"mode": "fixed", "text": "same"})])
    with pytest.raises(PlanError, match="errors"):
        build_plan(snap, pv)
    snap = fakefs.snapshot_of(fs, b"/t")
    raw = evaluate(snap, Recipe((Step("add", True, {"prefix": "x"}),)), ctx(), (0, 1))
    with pytest.raises(PlanError, match="validated"):
        build_plan(snap, raw)
    snap, pv = plan_for(fs, [("add", {"prefix": "-"})])
    with pytest.raises(PlanError, match="NAME_LEADING_DASH"):
        build_plan(snap, pv)
    assert build_plan(snap, pv, acks=required_acks(pv)).steps
    other = fakefs.snapshot_of(fs, b"/t")
    with pytest.raises(PlanError, match="different scan"):
        build_plan(other, pv, acks=required_acks(pv))


def test_plan_hash_covers_steps():
    fs = fs_with(["a", "b"])
    snap, pv = plan_for(fs, [("add", {"prefix": "x"})])
    p1 = build_plan(snap, pv, batch_id="11111111-0000-0000-0000-000000000000")
    p2 = build_plan(snap, pv, batch_id="11111111-0000-0000-0000-000000000000")
    p3 = build_plan(snap, pv, batch_id="22222222-0000-0000-0000-000000000000")
    assert p1.plan_hash == p2.plan_hash != p3.plan_hash


def test_strict_flags():
    fs = fs_with(["a", "b", "c"])
    fs.hardlink(b"/t/c", b"/t/c2")
    fs.sync_all()
    snap, pv = plan_for(fs, pairs={"a": "b", "b": "a", "c": "x", "c2": "y"})
    plan = build_plan(snap, pv)
    by = {(s.from_, s.kind): s.strict for s in plan.steps}
    assert all(s.strict for s in plan.steps if s.kind != DIRECT or s.from_ in (b"a", b"b"))
    assert by[(b"c", DIRECT)] and by[(b"c2", DIRECT)]          # shared inode -> strict
    fs2 = fs_with(["a"], weak=True)
    snap, pv = plan_for(fs2, [("add", {"prefix": "x"})])
    assert all(s.strict for s in build_plan(snap, pv, acks=required_acks(pv)).steps)
    fs3 = fs_with(["a"])
    snap, pv = plan_for(fs3, [("add", {"prefix": "x"})])
    assert not any(s.strict for s in build_plan(snap, pv).steps)


# --- research experiments ----------------------------------------------------------------------

def test_research_2_1_two_files_same_new_name_is_error_nothing_touched():
    fs = fs_with(["a1.txt", "a2.txt", "keep.txt"])
    before = fs.tree(b"/t")
    snap, pv = plan_for(fs, [("regex", {"pattern": r"a\d", "replacement": "same"})])
    assert {d.code for d in pv.rows[0].diagnostics} >= {"DUPLICATE_IN_BATCH"}
    with pytest.raises(PlanError):
        build_plan(snap, pv)
    assert fs.tree(b"/t") == before


def test_research_2_2_target_is_unselected_file():
    fs = fs_with(["x.txt", "b.txt"])
    snap, pv = plan_for(fs, [("replace", {"rows": [{"find": "x", "with": "b"}]})], select=[1])
    assert "TARGET_EXISTS" in {d.code for d in pv.rows[0].diagnostics}


def test_research_2_3_duplicate_suffix_decided_at_preview_time():
    fs = fs_with(["x.txt", "b.txt"])
    snap, pv = plan_for(fs, [("replace", {"rows": [{"find": "x", "with": "b"}]}), ("dupsuffix", {})], select=[1])
    plan = build_plan(snap, pv)
    assert pv.rows[0].new_text == "b_1.txt" and plan.items[0].new == b"b_1.txt"
    execute_on(fs, plan)
    assert contents(fs) == {b"b_1.txt": b"/t/x.txt", b"b.txt": b"/t/b.txt"}


@pytest.mark.parametrize("pairs,expect", [
    ({"a.txt": "b.txt", "b.txt": "a.txt"}, {b"b.txt": b"/t/a.txt", b"a.txt": b"/t/b.txt"}),
    ({"a.txt": "b.txt", "b.txt": "c.txt", "c.txt": "a.txt"},
     {b"b.txt": b"/t/a.txt", b"c.txt": b"/t/b.txt", b"a.txt": b"/t/c.txt"}),
])
def test_research_2_4_swaps_and_cycles_work(pairs, expect):
    fs = fs_with(list(pairs))
    snap, pv = plan_for(fs, pairs=pairs)
    plan = build_plan(snap, pv)
    assert kinds(plan)[0] == TO_TEMP and kinds(plan)[-1] == FROM_TEMP
    execute_on(fs, plan)
    assert contents(fs) == expect


@pytest.mark.parametrize("fold", [None, broad_key, fakefs.lower_fold])
def test_research_2_5_case_only_rename_really_happens(fold):
    fs = fs_with(["photo.JPG", "other.JPG"], fold=None if fold is None else (lambda n, f=fold: f(os.fsdecode(n)) if f is broad_key else f(n)))
    snap, pv = plan_for(fs, [("extension", {"mode": "lower"})])
    plan = build_plan(snap, pv)
    if fold is not None:
        assert kinds(plan) == [TO_TEMP, FROM_TEMP, TO_TEMP, FROM_TEMP]
    execute_on(fs, plan)
    assert set(contents(fs)) == {b"photo.jpg", b"other.jpg"}   # byte-exact names on disk


@pytest.mark.parametrize("steps,code,sev", [
    ([("replace", {"rows": [{"find": "one", "with": 'a:b?c*"d<<e>f|g'}]})], "NAME_WINDOWS_INVALID", "ERROR"),
    ([("name", {"mode": "remove"})], "BECOMES_HIDDEN", "ACK"),
    ([("name", {"mode": "remove"}), ("extension", {"mode": "remove"})], "NAME_EMPTY", "ERROR"),
    ([("name", {"mode": "fixed", "text": " four. ."}), ("extension", {"mode": "remove"})], "NAME_WINDOWS_INVALID",
     "ERROR"),
])
def test_research_2_6_problem_names_on_windows_rules(steps, code, sev):
    fs = fs_with(["one.txt"], strip=True, fold=fakefs.lower_fold)
    snap, pv = plan_for(fs, steps)
    assert code in {d.code for d in pv.rows[0].diagnostics if d.severity == sev}


def test_research_2_6_trailing_spaces_on_linux_are_ack_not_silent():
    fs = fs_with(["four.txt"])
    snap, pv = plan_for(fs, [("name", {"mode": "fixed", "text": " four. ."}), ("extension", {"mode": "remove"})])
    assert pv.rows[0].new_bytes == b" four. ." and "NAME_WHITESPACE" in required_acks(pv)


def test_research_2_10_folders_with_contents_deepest_first():
    fs = fs_with(["dirA/x.txt", "dirA/inner/y.txt", "dirB/z.txt", "top.txt"])
    snap, pv = plan_for(fs, [("add", {"suffix": "_R"})])
    plan = build_plan(snap, pv, acks=required_acks(pv))
    depth = [next(d for d in plan.dirs if d.d == s.d).path.count(b"/") for s in plan.steps]
    assert depth == sorted(depth, reverse=True)
    execute_on(fs, plan)
    assert contents(fs) == {b"dirA_R/x_R.txt": b"/t/dirA/x.txt", b"dirA_R/inner_R/y_R.txt": b"/t/dirA/inner/y.txt",
                            b"dirB_R/z_R.txt": b"/t/dirB/z.txt", b"top_R.txt": b"/t/top.txt"}


def test_research_2_11_very_long_name_is_error_before_anything_runs():
    fs = fs_with(["L" * 204, "short.txt"])
    snap, pv = plan_for(fs, [("add", {"suffix": "_" + "x" * 59})])
    long_row = next(r for r in pv.rows if snap.entries[r.entry_id].name.startswith(b"L"))
    assert "NAME_TOO_LONG" in {d.code for d in long_row.diagnostics}
    with pytest.raises(PlanError):
        build_plan(snap, pv)

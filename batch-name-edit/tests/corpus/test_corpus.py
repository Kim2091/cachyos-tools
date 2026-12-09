"""Unicode corpus (PLAN §6.5): every transform, and the full execute/undo cycle on real folders."""
import os
from collections import Counter

import pytest

import gen
from batch_name_edit.engine import faults, history, scan
from batch_name_edit.engine.executor import execute
from batch_name_edit.engine.model import Kind, Recipe, Step
from batch_name_edit.engine.pipeline import evaluate
from batch_name_edit.engine.planner import build_plan
from batch_name_edit.engine.transforms import ALL_KINDS
from batch_name_edit.engine.validate import required_acks, validate
from exec_helpers import VOPTS, real_tree
from golden.corpus import RECIPES
from helpers import ctx, snapshot

CORPUS = gen.load()

R = lambda *steps: Recipe(tuple(Step(k, True, p) for k, p in steps))  # noqa: E731

ALL = dict(RECIPES)
ALL.update({
    "add prefix/insert/suffix": R(("add", {"prefix": "Å_", "insert": "‍", "pos": 2, "suffix": " \U0001f600"})),
    "translate": R(("translate", {"table": [{"from": "é", "to": "e"}, {"from": "ı", "to": "i"},
                                            {"from": "\U0001f44d\U0001f3fd", "to": "+1"}]})),
    "upper + NFD": R(("case", {"mode": "upper"}), ("unicode", {"form": "NFD"})),
    "NFKC": R(("unicode", {"form": "NFKC"})),
    "regex on any character": R(("regex", {"pattern": r"(.)", "replacement": r"$1$1"})),
})

# Recipes for the real execute/undo cycle: each changes most names.
CYCLE = {
    "suffix": R(("add", {"suffix": "_x"})),
    "upper": R(("case", {"mode": "upper"})),
    "NFC": R(("unicode", {"form": "NFC"})),
    "accents off, spaces to _": R(("remove", {"accents": True}), ("replace", {"rows": [{"find": " ", "with": "_"}]})),
    "reverse": R(("name", {"mode": "reverse"})),
}


@pytest.fixture(autouse=True)
def state_home(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state")))
    faults.clear()
    yield
    faults.clear()


def test_names_file_is_current():
    with open(gen.PATH, encoding="ascii") as f:
        assert f.read() == gen.render(), "regenerate with: python3 tests/corpus/gen.py --write"


def test_every_step_kind_is_exercised():
    used = {s.kind for rec in ALL.values() for s in rec.steps}
    assert used == set(ALL_KINDS)


@pytest.mark.parametrize("title", list(ALL))
def test_every_transform_over_the_corpus(title):
    snap = snapshot((b"/data/x", [(n, Kind.DIR if d else Kind.FILE) for n, d, _ in CORPUS]))
    sel = tuple(range(len(snap.entries)))
    pv = validate(snap, evaluate(snap, ALL[title], ctx(), sel), VOPTS)
    assert len(pv.rows) == len(CORPUS)
    for r in pv.rows:
        if any(d.severity == "ERROR" for d in r.diagnostics):
            continue
        # anything not refused is a name Linux accepts
        assert r.new_bytes not in (b"", b".", b".."), (snap.entries[r.entry_id].name, r.new_bytes)
        assert b"/" not in r.new_bytes and b"\0" not in r.new_bytes
        assert len(r.new_bytes) <= 255
        if r.changed:
            assert r.new_bytes != snap.entries[r.entry_id].name


def _make(root):
    for n, is_dir, _ in CORPUS:
        p = os.path.join(os.fsencode(str(root)), n)
        if is_dir:
            os.mkdir(p)
            # names inside a folder that is itself renamed
            for inner in (b"inner \xff.txt", "inner café.txt".encode()):
                with open(os.path.join(p, inner), "wb") as f:
                    f.write(p + b"/" + inner)
        else:
            with open(p, "wb") as f:
                f.write(n)


def _plan_clean_rows(root, recipe):
    """Select every entry, then drop rows the preview refuses until nothing is refused."""
    snap = scan.scan_folder(os.path.realpath(os.fsencode(str(root))),
                            scan.ScanOptions(recursive=True, include_hidden=True))
    sel = tuple(e.id for e in snap.entries)
    for _ in range(20):
        pv = validate(snap, evaluate(snap, recipe, ctx(), sel), VOPTS)
        bad = {r.entry_id for r in pv.rows if any(d.severity == "ERROR" for d in r.diagnostics)}
        if not bad and not pv.has_errors:
            return snap, pv, build_plan(snap, pv, acks=required_acks(pv))
        sel = tuple(i for i in sel if i not in bad)
    raise AssertionError("preview never settled")


@pytest.mark.parametrize("title", list(CYCLE))
def test_execute_and_undo_cycle_over_the_corpus(realdir, title):
    _make(realdir)
    before = real_tree(realdir)
    snap, pv, plan = _plan_clean_rows(realdir, CYCLE[title])
    changed = sum(r.changed for r in pv.rows)
    # NFC changes only the decomposed names; the others change most of the corpus
    assert changed >= (2 if title == "NFC" else len(CORPUS) // 2), f"recipe changed only {changed} names"
    rep = execute(plan)
    assert rep.state == "complete", rep
    after = real_tree(realdir)
    # nothing lost, nothing altered: same inodes with the same contents, only names moved
    assert Counter(after.values()) == Counter(before.values())
    assert after != before
    u = history.undo(plan.batch_id)
    assert u.state == "complete", u
    assert real_tree(realdir) == before

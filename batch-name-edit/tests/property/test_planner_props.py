"""P1 (planner part, on FakeFS), P2, P5, P8 (PLAN §6.2)."""
import os
from collections import Counter

from hypothesis import HealthCheck, assume, event, given, settings
from hypothesis import strategies as st

from batch_name_edit.engine import fakefs, paths, planner
from batch_name_edit.engine.fsinfo import broad_key, name_key
from batch_name_edit.engine.model import CaseRule, Kind, Recipe, Step
from batch_name_edit.engine.pipeline import evaluate
from batch_name_edit.engine.planner import TO_TEMP, PlanError, build_plan
from batch_name_edit.engine.protected import ProtectedPaths
from batch_name_edit.engine.validate import ValidateOptions, required_acks, validate
from helpers import ctx

SET = settings(max_examples=250, deadline=None, suppress_health_check=[HealthCheck.too_slow])
OPTS = ValidateOptions(protected=ProtectedPaths(home=b"/home/u", user=b"u", app=(b"/none",)), euid=os.getuid())

# adversarial small name pool: case variants, NFC/NFD pairs, dots, spaces
POOL = [b"a", b"A", b"b", b"B", b"c", "é".encode(), "é".encode(), b"x.txt", b"X.TXT", b"y", b"d d"]
FOLDS = {
    "sensitive": None,
    "broad": lambda n: broad_key(os.fsdecode(n)),
    "lower": fakefs.lower_fold,
}


def build_fs(listing, fold, dirs=()):
    fs = fakefs.FakeFS(fold=FOLDS[fold])
    fs.make_dirs(b"/t")
    seen = set()
    for n in listing:
        k = FOLDS[fold](n) if FOLDS[fold] else n
        if k in seen:
            continue
        seen.add(k)
        if n in dirs:
            fs.make_dir(b"/t/" + n)
            fs.make_file(b"/t/" + n + b"/inside", content=b"in " + n)
        else:
            fs.make_file(b"/t/" + n, content=b"was " + n)
    fs.sync_all()
    return fs


def inodes(fs):
    return Counter((k, c) for _, (k, _, c) in fs.tree(b"/t").items())


@st.composite
def scenario(draw):
    fold = draw(st.sampled_from(sorted(FOLDS)))
    listing = draw(st.lists(st.sampled_from(POOL), min_size=1, max_size=7, unique=True))
    dirs = set(draw(st.lists(st.sampled_from(listing), max_size=2)))
    fs = build_fs(listing, fold, dirs)
    snap = fakefs.snapshot_of(fs, b"/t", recursive=False)
    n = len(snap.entries)
    order = draw(st.permutations(range(n)))
    sel = tuple(order[:draw(st.integers(1, n))])
    if draw(st.booleans()):
        targets = {snap.path_of(snap.entries[i]): draw(st.sampled_from(POOL)) for i in sel}
    else:  # permute the selected names (swaps, cycles), sometimes case-swapped (same-key renames)
        perm = draw(st.permutations([snap.entries[i].name for i in sel]))
        targets = {snap.path_of(snap.entries[i]): (n.swapcase() if draw(st.booleans()) else n)
                   for i, n in zip(sel, perm)}
    return fs, snap, sel, targets, fold


def preview_of(snap, sel, targets):
    return validate(snap, evaluate(snap, Recipe(), ctx(pairs=targets), sel), OPTS)


@SET
@given(scenario())
def test_p5_validator_agrees_with_brute_force_oracle(sc):
    fs, snap, sel, targets, fold = sc
    pv = preview_of(snap, sel, targets)
    d = snap.dirs[0]
    rule = d.key_rule
    final = {}   # entry id -> final name
    new = {r.entry_id: r.new_bytes for r in pv.rows}
    for e in snap.entries:
        final[e.id] = new.get(e.id, e.name)
    keys = Counter(name_key(n, rule) for n in final.values())
    for r in pv.rows:
        coll = {x.code for x in r.diagnostics} & {"DUPLICATE_IN_BATCH", "TARGET_EXISTS"}
        clash = r.changed and keys[name_key(r.new_bytes, rule)] > 1
        assert bool(coll) == clash, (snap.entries[r.entry_id].name, r.new_bytes, coll)


@SET
@given(scenario())
def test_p1_p2_valid_plans_execute_exactly_and_errors_never_plan(sc):
    fs, snap, sel, targets, fold = sc
    pv = preview_of(snap, sel, targets)
    before = inodes(fs)
    if pv.has_errors:
        event("preview has errors")
        try:
            build_plan(snap, pv, acks=required_acks(pv))
        except PlanError:
            pass
        else:
            raise AssertionError("P2: a plan was built from a preview with errors")
        assert inodes(fs) == before
        return
    if not any(r.changed for r in pv.rows):
        return
    plan = build_plan(snap, pv, acks=required_acks(pv))
    event("executed, with temp names" if any(s.kind == TO_TEMP for s in plan.steps) else "executed, direct only")
    alive = 0
    for s in plan.steps:
        alive += (s.kind == TO_TEMP) - (s.kind == "from_temp")
        assert alive <= 1, "more than one temporary name at a time"
    fd = fs.open_dir(b"/t")
    try:
        for s in plan.steps:
            fs.rename_noreplace(fd, s.from_, s.to)   # raises EEXIST if the plan were wrong
    finally:
        fs.close(fd)
    names_now = {p[3:] for p in fs.tree(b"/t") if p.count(b"/") == 2}
    expected = {r.new_bytes for r in pv.rows} | {e.name for e in snap.entries if e.id not in set(sel)}
    assert names_now == expected, "names on disk differ from the plan"
    assert inodes(fs) == before, "an inode, its type or its content changed"


# --- P8: locate after interruption at a random step ----------------------------------------------

@st.composite
def nested(draw):
    fs = fakefs.FakeFS()
    fs.make_dirs(b"/r")
    names = [b"p", b"q", b"s"]
    tree_dirs = [b"/r"]
    files = []
    for depth in range(3):
        parent = draw(st.sampled_from(tree_dirs))
        for n in draw(st.lists(st.sampled_from(names), min_size=1, max_size=3, unique=True)):
            p = parent + b"/" + n
            if p in tree_dirs:
                continue
            fs.make_dir(p)
            tree_dirs.append(p)
            f = p + b"/f"
            fs.make_file(f, content=f)
            files.append(f)
    fs.sync_all()
    snap = fakefs.snapshot_of(fs, b"/r")
    dir_entries = [e.id for e in snap.entries if e.kind is Kind.DIR]
    sel = tuple(draw(st.permutations(dir_entries)))
    # rename folders among their siblings: swaps/cycles force temp names
    targets = {}
    by_parent = {}
    for i in sel:
        by_parent.setdefault(snap.entries[i].dir_id, []).append(i)
    for ids in by_parent.values():
        if draw(st.booleans()):
            perm = draw(st.permutations([snap.entries[i].name for i in ids]))
            for i, n in zip(ids, perm):
                targets[snap.path_of(snap.entries[i])] = n
        else:
            for i in ids:
                targets[snap.path_of(snap.entries[i])] = draw(st.sampled_from(names + [b"z", b"w"]))
    return fs, snap, sel, targets


@SET
@given(nested(), st.data())
def test_p8_locate_finds_every_directory_and_item_after_partial_run(sc, data):
    fs, snap, sel, targets = sc
    pv = validate(snap, evaluate(snap, Recipe(), ctx(pairs=targets), sel), OPTS)
    assume(not pv.has_errors and any(r.changed for r in pv.rows))
    plan = build_plan(snap, pv, acks=required_acks(pv))
    dirs = {d.d: d for d in plan.dirs}
    temps = {}
    for s in plan.steps:
        if s.kind == TO_TEMP:
            temps.setdefault(s.i, []).append(s.to)
    cut = data.draw(st.integers(0, len(plan.steps)))
    event("cut inside the plan" if 0 < cut < len(plan.steps) else "cut at an end")
    event("with temp names" if temps else "no temp names")
    for s in plan.steps[:cut]:
        fd = fs.open_dir(dirs[s.d].path)
        try:
            fs.rename_noreplace(fd, s.from_, s.to)
        finally:
            fs.close(fd)
    dir_items = [paths.DirItem(os.path.join(dirs[it.d].path, it.old), (it.old, *temps.get(it.i, ()), it.new),
                               it.dev, it.ino) for it in plan.items if it.kind is Kind.DIR]
    want = [d.path for d in plan.dirs] + [os.path.join(dirs[it.d].path, it.old) for it in plan.items]
    loc = paths.locate(want, dir_items, fs)
    for d in plan.dirs:
        cur = loc[os.path.normpath(d.path)]
        assert cur is not None, d.path
        fd = fs.open_dir(cur)
        try:
            st_ = fs.statx(fd, b"")
            assert (st_.dev, st_.ino) == (d.dev, d.ino)
        finally:
            fs.close(fd)
    for it in plan.items:
        cur_dir = loc[os.path.normpath(dirs[it.d].path)]
        fd = fs.open_dir(cur_dir)
        try:
            hits = [n for n in (it.old, *temps.get(it.i, ()), it.new)
                    if (s := fs.statx_or_none(fd, n)) is not None and s.ino == it.ino]
        finally:
            fs.close(fd)
        assert hits, f"item {it.old!r} not found"

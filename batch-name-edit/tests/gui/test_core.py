"""The GUI's Qt-free core: listing, selection set (S1-S10), row states (PLAN §7.2, §7.3)."""
from dataclasses import replace

from batch_name_edit.engine import api
from batch_name_edit.engine.model import Diagnostic, Kind, PreviewRow
from batch_name_edit.gui.listing import Filter, natural_key, sort_ids, visible_ids
from batch_name_edit.gui.selection import SelectionSet, key_of
from batch_name_edit.gui.states import State, classify, diff, display_name
from helpers import snapshot

NAMES = ["b.txt", "a10.txt", "a2.txt", ".hidden", ("sub", Kind.DIR), "c.jpg"]


def snap(names=NAMES):
    return snapshot((b"/d", list(names)))


def ids_of(s, *names):
    by = {e.text: e.id for e in s.entries}
    return [by[n] for n in names]


# --- listing ---------------------------------------------------------------------------------

def test_filters_hide_rows_without_rescanning():
    s = snap()
    assert set(visible_ids(s, Filter())) == set(ids_of(s, "b.txt", "a10.txt", "a2.txt", "sub", "c.jpg"))
    assert ids_of(s, ".hidden")[0] in visible_ids(s, Filter(hidden=True))
    assert visible_ids(s, Filter(folders=False)) == ids_of(s, "b.txt", "a10.txt", "a2.txt", "c.jpg")
    assert visible_ids(s, Filter(files=False)) == ids_of(s, "sub")
    assert visible_ids(s, Filter(mask="*.TXT; *.nothing")) == ids_of(s, "b.txt", "a10.txt", "a2.txt")
    assert not Filter().needs_rescan(Filter(mask="x", hidden=True))
    assert Filter().needs_rescan(Filter(subfolders=True))
    assert not Filter(depth=2).needs_rescan(Filter(depth=5))            # depth matters only with subfolders


def test_natural_sort_and_stable_ties():
    s = snap()
    v = visible_ids(s, Filter(folders=False))
    assert [s.entries[i].text for i in sort_ids(s, v, "name", False)] == ["a2.txt", "a10.txt", "b.txt", "c.jpg"]
    assert [s.entries[i].text for i in sort_ids(s, v, "name", True)] == ["c.jpg", "b.txt", "a10.txt", "a2.txt"]
    assert natural_key("x") != natural_key("X")                         # exact text breaks the tie
    assert sort_ids(s, v, "size", False) == v                           # equal sizes keep scan order


# --- selection ---------------------------------------------------------------------------------

def sel_for(s):
    sel = SelectionSet()
    sel.folder_changed(s)
    return sel


def test_s1_identity_not_row_numbers_and_s5_sort_keeps_it():
    s = snap()
    sel = sel_for(s)
    vis = set(visible_ids(s, Filter()))
    sel.user_select(ids_of(s, "a2.txt", "c.jpg"), vis)
    order = sort_ids(s, list(vis), "name", True)
    assert sel.ids() == set(ids_of(s, "a2.txt", "c.jpg"))              # sorting does not touch it
    assert sel.ordered(order) == tuple(ids_of(s, "c.jpg", "a2.txt"))   # preview order follows the sort


def test_s2_s19_nothing_selected_after_listing():
    s = snap()
    sel = sel_for(s)
    assert len(sel) == 0 and sel.ordered(visible_ids(s, Filter())) == ()


def test_s3_hidden_rows_cannot_be_selected():
    s = snap()
    sel = sel_for(s)
    vis = set(visible_ids(s, Filter()))
    sel.user_select(ids_of(s, ".hidden", "b.txt"), vis)
    assert sel.ids() == set(ids_of(s, "b.txt"))


def test_s6_rescan_keeps_unchanged_drops_replaced_never_adds():
    s = snap()
    sel = sel_for(s)
    vis = set(visible_ids(s, Filter()))
    sel.user_select(ids_of(s, "b.txt", "a2.txt", "c.jpg"), vis)
    # rescan: b.txt replaced by a new file (new inode), c.jpg gone, new.txt appeared
    entries = []
    for e in s.entries:
        if e.text == "c.jpg":
            continue
        entries.append(replace(e, ino=e.ino + 10_000) if e.text == "b.txt" else e)
    new = replace(s, snapshot_id="s2", entries=tuple(replace(e, id=k) for k, e in enumerate(entries)))
    ch = sel.rescan(new)
    assert ch.dropped == 2
    assert {new.entries[i].text for i in sel.ids()} == {"a2.txt"}


def test_s7_filter_deselects_hidden_rows_and_restore_brings_them_back():
    s = snap()
    sel = sel_for(s)
    vis = set(visible_ids(s, Filter()))
    sel.user_select(ids_of(s, "b.txt", "sub"), vis)
    ch = sel.filter_changed(set(visible_ids(s, Filter(folders=False))))
    assert ch.hidden == 1 and sel.ids() == set(ids_of(s, "b.txt"))
    # showing the rows again does not re-select them ...
    assert sel.filter_changed(vis).hidden == 0 and sel.ids() == set(ids_of(s, "b.txt"))
    # ... only Restore does
    assert sel.restore_hidden(vis) == 1 and sel.ids() == set(ids_of(s, "b.txt", "sub"))


def test_s8_changing_folder_clears_selection_and_history():
    s = snap()
    sel = sel_for(s)
    vis = set(visible_ids(s, Filter()))
    sel.user_select(ids_of(s, "b.txt"), vis)
    sel.user_select(ids_of(s, "c.jpg"), vis)
    sel.folder_changed(snap(["x"]))
    assert len(sel) == 0 and not sel.can_restore_previous


def test_s9_replaced_notice_and_restore_previous():
    s = snap()
    sel = sel_for(s)
    vis = set(visible_ids(s, Filter()))
    many = ids_of(s, "b.txt", "a2.txt", "c.jpg")
    sel.user_select(many, vis, "menu")
    ch = sel.user_select(ids_of(s, "sub"), vis, "click")
    assert ch.replaced == 3
    assert sel.user_select(ids_of(s, "sub", "b.txt"), vis, "click").replaced == 0     # extending is not replacing
    sel.restore_previous(vis)
    assert sel.ids() == set(ids_of(s, "sub"))
    sel.restore_previous(vis)
    assert sel.ids() == set(many)


def test_s9_history_keeps_twenty():
    s = snapshot((b"/d", [f"f{i}" for i in range(30)]))
    sel = sel_for(s)
    vis = set(range(30))
    for i in range(30):
        sel.user_select([i], vis)
    n = 0
    while sel.can_restore_previous:
        sel.restore_previous(vis)
        n += 1
    assert n == 20


def test_s10_pinned_selection_ignores_clicks_and_keys_not_menu():
    s = snap()
    sel = sel_for(s)
    vis = set(visible_ids(s, Filter()))
    sel.user_select(ids_of(s, "b.txt"), vis)
    sel.pinned = True
    assert sel.user_select(ids_of(s, "c.jpg"), vis, "click").refused
    assert sel.user_select(ids_of(s, "c.jpg"), vis, "key").refused
    assert sel.ids() == set(ids_of(s, "b.txt"))
    sel.user_select(ids_of(s, "c.jpg", "b.txt"), vis, "menu")
    assert sel.ids() == set(ids_of(s, "c.jpg", "b.txt"))
    assert sel.filter_changed(set(ids_of(s, "b.txt"))).hidden == 1    # S6/S7 still apply when pinned


def test_s4_after_a_run_the_same_entries_stay_selected_under_new_names():
    s = snap()
    sel = sel_for(s)
    vis = set(visible_ids(s, Filter()))
    sel.user_select(ids_of(s, "b.txt"), vis)
    e = s.entries[ids_of(s, "b.txt")[0]]
    renamed = tuple(replace(x, name=b"B.txt", text="B.txt") if x.id == e.id else x for x in s.entries)
    new = replace(s, snapshot_id="after", entries=renamed)
    sel.after_run(new, {key_of(s, e): b"B.txt"})
    assert [new.entries[i].text for i in sel.ids()] == ["B.txt"]


# --- states ------------------------------------------------------------------------------------

def row(**kw):
    base = dict(entry_id=0, new_text="x", new_bytes=b"x", changed=True)
    base.update(kw)
    return PreviewRow(**base)


def test_states_always_have_text():
    assert classify(None).state is State.NONE
    assert classify(row(changed=False)).text == "no change"
    assert classify(row()).text == "will change"
    assert classify(row(adjusted=True)).state is State.ADJUSTED
    w = classify(row(diagnostics=(Diagnostic("ACK", "BECOMES_HIDDEN", "will become hidden"),)))
    assert w.state is State.WARNING and w.text == "will become hidden"
    c = classify(row(diagnostics=(Diagnostic("ERROR", "DUPLICATE_IN_BATCH", "dup", (0, 14)),)),
                 lambda i: f"row {i} (b.txt)")
    assert c.state is State.CONFLICT and c.text == "same new name as row 14 (b.txt)" and c.related == (14,)
    t = classify(row(diagnostics=(Diagnostic("ERROR", "TARGET_EXISTS", "an existing file that is not selected"),)))
    assert t.state is State.CONFLICT
    i = classify(row(diagnostics=(Diagnostic("ERROR", "NAME_TOO_LONG", "too long: 262 of 255 bytes"),)))
    assert i.state is State.INVALID and "262" in i.text


def test_diff_spans_and_display_marks():
    removed, added = diff("IMG_001.JPG", "Photo 001.jpg")
    assert removed and added
    assert diff("same", "same") == ((), ())
    assert display_name("a‮b\x01\udcff") == "a[RLO]b\\x01\\xff"


def test_preview_selection_follows_the_given_order():
    s = snap()
    rec = api.Recipe((api.Step("numbering", True, {"mode": "prefix"}),))
    order = ids_of(s, "c.jpg", "a2.txt")
    pv = api.preview_selection(s, rec, order).preview
    assert [r.entry_id for r in pv.rows] == order
    assert pv.rows[0].new_text.startswith("1") and pv.rows[1].new_text.startswith("2")

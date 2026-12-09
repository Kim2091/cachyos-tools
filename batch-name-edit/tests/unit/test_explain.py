"""api.explain ("Why this name?") ends at exactly the name the preview shows, for every row."""
import os

from batch_name_edit.engine import api
from batch_name_edit.engine.model import Recipe, Step


def test_explain_matches_the_preview(tmp_path):
    for n in ("b.txt", "a.txt", "c.txt", "x_1.txt"):
        (tmp_path / n).touch()
    snap = api.scan_folder(os.fsencode(str(tmp_path)))
    recipe = Recipe((Step("name", True, {"mode": "fixed", "text": "x"}),
                     Step("numbering", True, {"mode": "suffix", "start": 1, "step": 1}),
                     Step("dupsuffix", True, {})))
    by = {e.text: e.id for e in snap.entries}
    sel = [by["c.txt"], by["a.txt"], by["b.txt"]]
    ctx = api.make_context()
    res = api.preview_selection(snap, recipe, sel, ctx)
    for r in res.preview.rows:
        tr = api.explain(snap, recipe, sel, ctx, r.entry_id)
        assert tr[0] == ("start", snap.entries[r.entry_id].text)
        assert tr[-1][1] == r.new_text, (tr, r.new_text)
    # c is first in the visible order: it gets number 1, and x_1 exists, so the duplicate
    # suffix moves it on; the trace shows that last step
    tr = api.explain(snap, recipe, sel, ctx, by["c.txt"])
    assert [k for k, _ in tr] == ["start", "name", "numbering", "dupsuffix"]

"""PLAN §6.7: 100k rows, three active steps, everything selected: preview <= 1.5 s."""
import time

import pytest

from batch_name_edit.engine.model import CaseRule, Recipe, Step
from batch_name_edit.engine.pipeline import evaluate
from helpers import ctx, snapshot

N = 100_000


def test_preview_100k_three_steps():
    snap = snapshot((b"/data/photos", [f"IMG_{i:06d} holiday.JPG" for i in range(N)]))
    rec = Recipe((Step("replace", True, {"rows": [{"find": "IMG_", "with": "Photo "}]}),
                  Step("case", True, {"mode": "title"}),
                  Step("numbering", True, {"mode": "suffix", "pad": 6})))
    sel = tuple(range(N))
    t = time.perf_counter()
    pv = evaluate(snap, rec, ctx(), sel)
    dt = time.perf_counter() - t
    print(f"\n100k preview (3 steps): {dt:.2f} s")
    assert pv.rows[5].new_text == "Photo 000005 Holiday_000006.JPG"
    assert dt <= 1.5


@pytest.mark.parametrize("rule", [CaseRule.SENSITIVE, CaseRule.INSENSITIVE])
def test_preview_two_selected_in_100k_folder(rule):
    snap = snapshot((b"/data/photos", [f"IMG_{i:06d}.JPG" for i in range(N)]), case_rule=rule)
    rec = Recipe((Step("case", True, {"mode": "lower"}), Step("dupsuffix", True, {})))
    t = time.perf_counter()
    evaluate(snap, rec, ctx(), (5, 70_000))
    dt = time.perf_counter() - t
    print(f"\n2 of 100k with duplicate suffix: {dt * 1000:.0f} ms")
    assert dt <= 0.1

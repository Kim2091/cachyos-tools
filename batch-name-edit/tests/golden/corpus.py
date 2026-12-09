"""Golden corpus (PLAN §6.1): fixed names x recipes -> expected names, reviewed once by a human.

Regenerate with:  PYTHONPATH=src:tests python3 tests/golden/corpus.py --write
then read tests/golden/REVIEW.md and commit both files only if every row looks right.
"""
from __future__ import annotations

import json
import os
import sys

from batch_name_edit.engine.model import Kind, Recipe, Step
from batch_name_edit.engine.pipeline import evaluate
from helpers import ctx, snapshot

HERE = os.path.dirname(os.path.abspath(__file__))

NAMES = [
    "IMG_0001.JPG", "IMG_0002.jpeg", "holiday photo 2024-03-07.jpg", "a.tar.gz", ".bashrc", "README",
    "Mr. Smith notes", "café.txt", "café.txt", "emoji_😀👍🏽.png", "日本語.txt", "عربي.txt",
    "the lord of the rings - part ii.mkv", "  spaced   out  .txt", "x.verylongextension_over20",
    ("Folder.d", Kind.DIR),
]

R = lambda *steps, **opts: Recipe(tuple(Step(k, True, p) for k, p in steps), opts)  # noqa: E731

RECIPES = {
    "lowercase everything": R(("case", {"mode": "lower"}), ("extension", {"mode": "lower"})),
    "smart title, roman numerals": R(("case", {"mode": "smart", "roman": True})),
    "regex swap words": R(("regex", {"pattern": r"^(\w+)\s+(\w+)", "replacement": r"\u$2 \U$1"})),
    "replace spaces with underscores": R(("replace", {"rows": [{"find": " ", "with": "_"}]})),
    "remove accents + collapse + trim": R(("remove", {"accents": True, "collapse_spaces": True, "trim": True})),
    "prefix numbering padded": R(("numbering", {"mode": "prefix", "pad": 3, "separator": " - "})),
    "modified date prefix (UTC)": R(("date", {"mode": "prefix", "zone": "utc"})),
    "folder suffix + extension upper": R(("folder", {"mode": "suffix"}), ("extension", {"mode": "upper"})),
    "first 3 removed, moved to end": R(("move", {"source": "first", "n": 3, "dest": "end", "separator": "~"})),
    "fixed name + dup suffix": R(("name", {"mode": "fixed", "text": "pic"}), ("dupsuffix", {})),
    "reverse + NFC": R(("name", {"mode": "reverse"}), ("unicode", {"form": "NFC"})),
    "reformat ISO date": R(("name", {"mode": "redate", "to_format": "%d.%m.%Y"})),
}


def compute() -> dict[str, list[list[str]]]:
    snap = snapshot((b"/home/user/Pictures", NAMES))
    sel = tuple(range(len(snap.entries)))
    out = {}
    for title, rec in RECIPES.items():
        pv = evaluate(snap, rec, ctx(), sel)
        out[title] = [[snap.entries[r.entry_id].text, r.new_text,
                       ",".join(d.code for d in r.diagnostics)] for r in pv.rows]
    return out


def _md(data) -> str:
    lines = ["# Golden corpus: review once", "",
             "Every row: original name -> new name. Check each table; `(same)` means unchanged.",
             "Folder rows are marked `[folder]`. Context: now = 2023-11-14 22:13:20 UTC, all files modified then.", ""]
    for title, rows in data.items():
        lines += [f"## {title}", "", "| original | new | notes |", "|---|---|---|"]
        for old, new, diag in rows:
            show = lambda s: "`" + s.encode("unicode_escape").decode() + "`" if any(  # noqa: E731
                0x300 <= ord(c) <= 0x36F for c in s) else "`" + s + "`"
            o = show(old) + (" [folder]" if old == "Folder.d" else "")
            lines.append(f"| {o} | {'(same)' if new == old else show(new)} | {diag} |")
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    data = compute()
    if "--write" in sys.argv:
        with open(os.path.join(HERE, "expected.json"), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.write("\n")
        with open(os.path.join(HERE, "REVIEW.md"), "w", encoding="utf-8") as f:
            f.write(_md(data))
    else:
        print(_md(data))

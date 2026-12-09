"""Row states and the character diff (PLAN §7.3, §7.4). No Qt.

Every state has an icon name and a status text as well as a colour role, so it never relies
on colour alone and stays readable on selected rows.
"""
from __future__ import annotations

import difflib
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
from typing import Callable

from ..engine.model import PreviewRow


class State(Enum):
    NONE = "none"                # not selected
    UNCHANGED = "unchanged"
    CHANGE = "change"
    ADJUSTED = "adjusted"        # numbered by the duplicate-suffix step
    WARNING = "warning"          # needs an acknowledgement
    CONFLICT = "conflict"        # an error naming another row or an existing file
    INVALID = "invalid"          # an error about this name alone


# sort rank for the Status column: problems first
RANK = {State.CONFLICT: 0, State.INVALID: 1, State.WARNING: 2, State.ADJUSTED: 3, State.CHANGE: 4,
        State.UNCHANGED: 5, State.NONE: 6}
# freedesktop icon names
ICON = {State.NONE: None, State.UNCHANGED: None, State.CHANGE: "go-next", State.ADJUSTED: "dialog-information",
        State.WARNING: "dialog-warning", State.CONFLICT: "emblem-important", State.INVALID: "dialog-error"}


@dataclass(frozen=True)
class RowState:
    state: State
    text: str
    related: tuple[int, ...] = ()        # entry ids of the other rows in a conflict
    codes: tuple[str, ...] = ()


def classify(row: PreviewRow | None, row_label: Callable[[int], str] | None = None) -> RowState:
    """``row`` is None for an unselected row. ``row_label(entry_id)`` names another row for the
    status text, e.g. "row 14 (b.txt)"; without it only the engine's message is shown."""
    if row is None:
        return RowState(State.NONE, "")
    errors = [d for d in row.diagnostics if d.severity == "ERROR"]
    acks = [d for d in row.diagnostics if d.severity == "ACK"]
    codes = tuple(d.code for d in row.diagnostics)
    if errors:
        d = errors[0]
        related = tuple(i for i in d.related if i != row.entry_id)
        if related:
            if row_label is not None:
                text = "same new name as " + ", ".join(row_label(i) for i in related[:3])
                if len(related) > 3:
                    text += f" and {len(related) - 3} more"
            else:
                text = d.message
            return RowState(State.CONFLICT, text, related, codes)
        state = State.CONFLICT if "EXIST" in d.code or "TAKEN" in d.code else State.INVALID
        return RowState(state, d.message, (), codes)
    if acks:
        return RowState(State.WARNING, acks[0].message, (), codes)
    if not row.changed:
        return RowState(State.UNCHANGED, "no change", (), codes)
    if row.adjusted:
        return RowState(State.ADJUSTED, "numbered to avoid a duplicate", (), codes)
    return RowState(State.CHANGE, "will change", (), codes)


@lru_cache(maxsize=4096)
def diff(old: str, new: str) -> tuple[tuple[tuple[int, int], ...], tuple[tuple[int, int], ...]]:
    """(removed spans in old, added spans in new) as (start, end) character offsets.
    Computed for visible rows only and cached (PLAN §7.3)."""
    removed, added = [], []
    for op, a0, a1, b0, b1 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if op in ("replace", "delete"):
            removed.append((a0, a1))
        if op in ("replace", "insert"):
            added.append((b0, b1))
    return tuple(removed), tuple(added)


# Bidi controls are drawn as visible marks; each cell is isolated (FSI ... PDI) by the view.
BIDI_CONTROLS = {"‎": "[LRM]", "‏": "[RLM]", "؜": "[ALM]", "‪": "[LRE]", "‫": "[RLE]",
                 "‬": "[PDF]", "‭": "[LRO]", "‮": "[RLO]", "⁦": "[LRI]", "⁧": "[RLI]",
                 "⁨": "[FSI]", "⁩": "[PDI]"}


def display_name(text: str) -> str:
    """A name as shown in a cell: bidi controls and C0/C1 controls as visible marks,
    undecodable bytes (surrogate escapes) as \\xNN."""
    out = []
    for c in text:
        o = ord(c)
        if c in BIDI_CONTROLS:
            out.append(BIDI_CONTROLS[c])
        elif 0xDC80 <= o <= 0xDCFF:
            out.append(f"\\x{o - 0xDC00:02x}")
        elif o < 0x20 or 0x7F <= o < 0xA0:
            out.append(f"\\x{o:02x}")
        else:
            out.append(c)
    return "".join(out)

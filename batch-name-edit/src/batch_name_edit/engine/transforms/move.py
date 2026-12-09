"""Step 7: Move/Copy parts (PLAN §4.3)."""

from __future__ import annotations

from .base import ParamError, Row, StepImpl, clamp_index, graphemes, one_of, range_slice


class MoveStep(StepImpl):
    KIND = "move"
    DEFAULTS = {"source": "first", "n": 0, "range_from": 0, "range_to": 0, "action": "move",
                "dest": "end", "pos": 0, "separator": ""}

    def __init__(self, params, env, step_id):
        super().__init__(params, env, step_id)
        p = self.p
        one_of("move", "source", p["source"], ("first", "last", "range"))
        one_of("move", "action", p["action"], ("move", "copy"))
        one_of("move", "dest", p["dest"], ("start", "end", "pos"))
        if p["n"] < 0:
            raise ParamError("move: n must not be negative")
        if p["source"] == "range" and (p["range_from"] == 0 or p["range_to"] == 0):
            raise ParamError("move: a range needs both 'from' and 'to'")
        if "/" in p["separator"]:
            raise ParamError("move: the separator cannot contain '/'")

    def is_identity(self) -> bool:
        return self.p["source"] != "range" and self.p["n"] == 0

    def apply(self, row: Row) -> None:
        p = self.p
        g = graphemes(row.stem)
        if p["source"] == "first":
            a, b = 0, min(p["n"], len(g))
        elif p["source"] == "last":
            a, b = max(0, len(g) - p["n"]), len(g)
        else:
            a, b = range_slice(g, p["range_from"], p["range_to"])
        part = "".join(g[a:b])
        if not part:
            return
        rest = g[:a] + g[b:] if p["action"] == "move" else g
        if p["dest"] == "start":
            k = 0
        elif p["dest"] == "end":
            k = len(rest)
        else:
            k = clamp_index(p["pos"], len(rest))
        left, right = "".join(rest[:k]), "".join(rest[k:])
        sep = p["separator"]
        row.stem = left + (sep if left else "") + part + (sep if right else "") + right

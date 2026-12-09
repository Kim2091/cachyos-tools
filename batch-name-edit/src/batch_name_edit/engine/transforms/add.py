"""Step 8: Add (PLAN §4.3)."""

from __future__ import annotations

from .. import tags
from .base import ParamError, Row, StepImpl, clamp_index, graphemes


def word_space(s: str) -> str:
    out = []
    prev = ""
    for c in s:
        if c.isupper() and prev and (prev.islower() or prev.isdigit()):
            out.append(" ")
        out.append(c)
        prev = c
    return "".join(out)


class AddStep(StepImpl):
    KIND = "add"
    DEFAULTS = {"prefix": "", "insert": "", "pos": 0, "suffix": "", "word_space": False}

    def __init__(self, params, env, step_id):
        super().__init__(params, env, step_id)
        self.fields = {}
        for k in ("prefix", "insert", "suffix"):
            try:
                self.fields[k] = tags.compile_field(self.p[k])
            except tags.TagError as e:
                raise ParamError(f"add ({k}): {e}") from None
            env.uses_dir_count |= self.fields[k].uses_dir_count

    def is_identity(self) -> bool:
        return not (self.p["prefix"] or self.p["insert"] or self.p["suffix"] or self.p["word_space"])

    def apply(self, row: Row) -> None:
        ev = lambda k: tags.evaluate(self.fields[k], row, self.env, f"{self.step_id}.{k}")  # noqa: E731
        pre, ins, suf = ev("prefix"), ev("insert"), ev("suffix")
        s = row.stem
        if self.p["word_space"]:
            s = word_space(s)
        if ins:
            g = graphemes(s)
            k = clamp_index(self.p["pos"], len(g))
            s = "".join(g[:k]) + ins + "".join(g[k:])
        row.stem = pre + s + suf

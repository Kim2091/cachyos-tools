"""Step 1: Regex (PLAN §4.3)."""

from __future__ import annotations

import regex

from . import template
from .base import ParamError, Row, RowError, StepImpl, one_of

TIMEOUT_S = 0.05


def _simple_pattern(pat: str) -> tuple[str, set[int]]:
    out, seen = [], set()
    i = 0
    while i < len(pat):
        c = pat[i]
        if c == "%" and i + 1 < len(pat):
            d = pat[i + 1]
            if d == "%":
                out.append("%")
                i += 2
                continue
            if d in "123456789":
                n = int(d)
                if n in seen:
                    raise ParamError(f"regex (simple): %{n} appears twice in the pattern")
                seen.add(n)
                out.append(f"(?P<g{n}>.*?)")
                i += 2
                continue
        out.append(regex.escape(c))
        i += 1
    return "".join(out), seen


def _simple_replacement(rep: str, seen: set[int]) -> tuple:
    toks = []
    buf = []
    i = 0
    while i < len(rep):
        c = rep[i]
        if c == "%" and i + 1 < len(rep) and rep[i + 1] in "%123456789":
            d = rep[i + 1]
            if d == "%":
                buf.append("%")
            else:
                if int(d) not in seen:
                    raise ParamError(f"regex (simple): the replacement uses %{d}, which the pattern does not have")
                if buf:
                    toks.append(template.Lit("".join(buf)))
                    buf = []
                toks.append(template.Ref(f"g{d}"))
            i += 2
            continue
        buf.append(c)
        i += 1
    if buf:
        toks.append(template.Lit("".join(buf)))
    return tuple(toks)


class RegexStep(StepImpl):
    KIND = "regex"
    DEFAULTS = {"pattern": "", "replacement": "", "ignore_case": False, "include_ext": False,
                "mode": "all"}

    def __init__(self, params, env, step_id):
        super().__init__(params, env, step_id)
        p = self.p
        one_of("regex", "mode", p["mode"], ("all", "first", "whole", "simple"))
        self.rx = None
        if not p["pattern"]:
            return
        flags = regex.V0 | regex.DOTALL | (regex.IGNORECASE | regex.FULLCASE if p["ignore_case"] else 0)
        try:
            if p["mode"] == "simple":
                pat, seen = _simple_pattern(p["pattern"])
                self.rx = regex.compile(pat, flags)
                self.toks = _simple_replacement(p["replacement"], seen)
            else:
                self.rx = regex.compile(p["pattern"], flags)
                self.toks = template.parse(p["replacement"])
                template.check_refs(self.toks, self.rx.groups, dict(self.rx.groupindex))
        except regex.error as e:
            raise ParamError(f"regex: the pattern is not valid: {e}") from None
        except template.TemplateError as e:
            raise ParamError(f"regex: {e}") from None

    def is_identity(self) -> bool:
        return self.rx is None

    def apply(self, row: Row) -> None:
        if self.rx is None:
            return
        text = row.name if self.p["include_ext"] else row.stem
        mode = self.p["mode"]
        rep = lambda m: template.expand(self.toks, m)  # noqa: E731
        try:
            if mode == "all":
                new = self.rx.sub(rep, text, timeout=TIMEOUT_S)
            elif mode == "first":
                new = self.rx.sub(rep, text, count=1, timeout=TIMEOUT_S)
            elif mode == "whole":
                m = self.rx.search(text, timeout=TIMEOUT_S)
                new = rep(m) if m else text
            else:
                m = self.rx.fullmatch(text, timeout=TIMEOUT_S)
                new = rep(m) if m else text
        except TimeoutError:
            raise RowError("REGEX_TIMEOUT", "the regular expression took too long on this name") from None
        if self.p["include_ext"]:
            row.set_name(new, self.env)
        else:
            row.stem = new

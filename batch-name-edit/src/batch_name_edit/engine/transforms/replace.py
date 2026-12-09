"""Step 3: Replace (PLAN §4.3). Rows apply top to bottom; no magic prefixes; regex is step 1."""

from __future__ import annotations

import regex

from .. import tags
from .base import ParamError, Row, RowError, StepImpl, one_of

TIMEOUT_S = 0.05


class _Rule:
    def __init__(self, find: str, with_: str, p: dict, idx: int):
        self.wild = p["wildcards"]
        pat = []
        if self.wild:
            for c in find:
                pat.append("(.*?)" if c == "*" else r"(\X)" if c == "?" else regex.escape(c))
        else:
            pat.append(regex.escape(find))
        body = "".join(pat)
        anchor = p["anchor"]
        if anchor == "start":
            body = r"\A" + body
        elif anchor == "end":
            body = body + r"\Z"
        elif anchor == "whole":
            body = r"\A" + body + r"\Z"
        flags = regex.V0 | regex.DOTALL | (0 if p["match_case"] else regex.IGNORECASE | regex.FULLCASE)
        self.rx = regex.compile(body, flags)
        try:
            self.field = tags.compile_field(with_)
        except tags.TagError as e:
            raise ParamError(f"replace row {idx + 1}: {e}") from None
        if self.wild:
            n_caps = sum(1 for c in find if c in "*?")
            n_use = sum(1 for part in self.field.parts if isinstance(part, str) for c in part if c in "*?")
            if n_use > n_caps:
                raise ParamError(f"replace row {idx + 1}: 'with' uses {n_use} wildcards but 'find' has {n_caps}")


class ReplaceStep(StepImpl):
    KIND = "replace"
    DEFAULTS = {"rows": [], "match_case": True, "occurrence": "all", "n": 1, "anchor": "anywhere",
                "wildcards": False}

    def __init__(self, params, env, step_id):
        super().__init__(params, env, step_id)
        p = self.p
        one_of("replace", "occurrence", p["occurrence"], ("all", "first", "last", "nth"))
        one_of("replace", "anchor", p["anchor"], ("anywhere", "start", "end", "whole"))
        if p["occurrence"] == "nth" and p["n"] < 1:
            raise ParamError("replace: N must be 1 or more")
        self.rules = []
        for i, r in enumerate(p["rows"]):
            if not isinstance(r, dict) or set(r) - {"find", "with"} or not isinstance(r.get("find", ""), str) \
                    or not isinstance(r.get("with", ""), str):
                raise ParamError(f"replace row {i + 1}: expected {{'find': text, 'with': text}}")
            if r.get("find", ""):
                rule = _Rule(r["find"], r.get("with", ""), p, i)
                env.uses_dir_count |= rule.field.uses_dir_count
                self.rules.append(rule)

    def is_identity(self) -> bool:
        return not self.rules

    def apply(self, row: Row) -> None:
        for i, rule in enumerate(self.rules):
            with_ = tags.evaluate(rule.field, row, self.env, f"{self.step_id}.rows.{i}")
            try:
                ms = list(rule.rx.finditer(row.stem, timeout=TIMEOUT_S))
            except TimeoutError:
                raise RowError("REPLACE_TIMEOUT", "the wildcard pattern took too long on this name") from None
            occ = self.p["occurrence"]
            if occ == "first":
                ms = ms[:1]
            elif occ == "last":
                ms = ms[-1:]
            elif occ == "nth":
                ms = ms[self.p["n"] - 1:self.p["n"]]
            if not ms:
                continue
            out, last = [], 0
            s = row.stem
            for m in ms:
                out.append(s[last:m.start()])
                out.append(self._expand(with_, m) if rule.wild else with_)
                last = m.end()
            out.append(s[last:])
            row.stem = "".join(out)

    @staticmethod
    def _expand(with_: str, m) -> str:
        caps = iter(m.groups())
        return "".join((next(caps, "") or "") if c in "*?" else c for c in with_)

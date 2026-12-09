"""Step 4: Character translations (PLAN §4.3). Single pass over graphemes; output is never re-translated."""

from __future__ import annotations

import re

from .base import ParamError, Row, StepImpl, graphemes

_UPLUS = re.compile(r"^(?:U\+[0-9A-Fa-f]{1,6})(?:\s+U\+[0-9A-Fa-f]{1,6})*$")


def parse_from(s: str) -> str:
    if _UPLUS.match(s.strip()):
        cps = [int(t[2:], 16) for t in s.split()]
        if any(cp > 0x10FFFF for cp in cps):
            raise ParamError(f"translations: {s!r} is beyond U+10FFFF")
        if any(0xD800 <= cp <= 0xDFFF for cp in cps):
            raise ParamError(f"translations: {s!r} is a surrogate, not a character")
        s = "".join(map(chr, cps))
    if len(graphemes(s)) != 1:
        raise ParamError(f"translations: 'from' must be exactly one character (got {s!r})")
    return s


class TranslateStep(StepImpl):
    KIND = "translate"
    DEFAULTS = {"table": []}

    def __init__(self, params, env, step_id):
        super().__init__(params, env, step_id)
        self.map: dict[str, str] = {}
        for i, r in enumerate(self.p["table"]):
            if not isinstance(r, dict) or set(r) - {"from", "to"} or not isinstance(r.get("from"), str) \
                    or not isinstance(r.get("to", ""), str):
                raise ParamError(f"translations row {i + 1}: expected {{'from': text, 'to': text}}")
            f = parse_from(r["from"])
            if f in self.map:
                raise ParamError(f"translations: {f!r} is listed twice")
            self.map[f] = r.get("to", "")

    def is_identity(self) -> bool:
        return not self.map

    def apply(self, row: Row) -> None:
        if self.map:
            row.stem = "".join(self.map.get(g, g) for g in graphemes(row.stem))

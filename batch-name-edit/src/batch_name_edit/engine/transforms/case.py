"""Step 5: Case (PLAN §4.3)."""

from __future__ import annotations

import re

from ..text import sentence_case, title_case, word_spans
from .base import ParamError, Row, StepImpl, one_of

SMALL_WORDS = ("a", "an", "and", "as", "at", "but", "by", "for", "from", "in", "into", "nor", "of",
               "on", "or", "over", "per", "the", "to", "vs", "via", "with")
_ROMAN = re.compile(r"^(?=[IVX])X{0,3}(IX|IV|V?I{0,3})$", re.IGNORECASE)


class CaseStep(StepImpl):
    KIND = "case"
    DEFAULTS = {"mode": "same", "exceptions": [], "small_words": list(SMALL_WORDS), "roman": False}

    def __init__(self, params, env, step_id):
        super().__init__(params, env, step_id)
        p = self.p
        one_of("case", "mode", p["mode"], ("same", "lower", "upper", "title", "sentence", "smart"))
        for k in ("exceptions", "small_words"):
            if not all(isinstance(w, str) and w.strip() for w in p[k]):
                raise ParamError(f"case: {k} must be a list of non-empty words")
        self.small = {w.casefold() for w in p["small_words"]}
        self.exc = {}
        for w in p["exceptions"]:
            k = w.casefold()
            if k in self.exc and self.exc[k] != w:
                raise ParamError(f"case: the exception {w!r} is listed twice with different spellings")
            self.exc[k] = w

    def is_identity(self) -> bool:
        return self.p["mode"] == "same" and not self.exc and not self.p["roman"]

    def apply(self, row: Row) -> None:
        s = row.stem
        mode = self.p["mode"]
        if mode == "lower":
            s = s.lower()
        elif mode == "upper":
            s = s.upper()
        elif mode == "title":
            s = title_case(s)
        elif mode == "sentence":
            s = sentence_case(s)
        elif mode == "smart":
            s = title_case(s)
            spans = word_spans(s)
            out, last = [], 0
            for i, (a, b) in enumerate(spans):
                out.append(s[last:a])
                w = s[a:b]
                out.append(w.lower() if 0 < i < len(spans) - 1 and w.casefold() in self.small else w)
                last = b
            out.append(s[last:])
            s = "".join(out)
        if self.exc or self.p["roman"]:
            parts, last = [], 0
            for a, b in word_spans(s):
                w = s[a:b]
                parts.append(s[last:a])
                if w.casefold() in self.exc:
                    w = self.exc[w.casefold()]
                elif self.p["roman"] and _ROMAN.match(w):
                    w = w.upper()
                parts.append(w)
                last = b
            parts.append(s[last:])
            s = "".join(parts)
        row.stem = s

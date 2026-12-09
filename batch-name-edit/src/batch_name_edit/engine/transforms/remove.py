"""Step 6: Remove (PLAN §4.3). Sub-steps run in the fixed order of the plan."""

from __future__ import annotations

import re
import unicodedata

from ..text import word_spans
from .base import ParamError, Row, StepImpl, graphemes, one_of, range_slice


def parse_char_set(spec: str) -> set[str]:
    """Characters to remove; ``a-z`` is a range. A '-' at the start or end is literal."""
    out: set[str] = set()
    i, n = 0, len(spec)
    while i < n:
        if i + 2 < n and spec[i + 1] == "-":
            a, b = ord(spec[i]), ord(spec[i + 2])
            if a > b:
                raise ParamError(f"remove: the range {spec[i]}-{spec[i + 2]} is backwards")
            if b - a > 0x10000:
                raise ParamError(f"remove: the range {spec[i]}-{spec[i + 2]} is too large")
            out.update(chr(c) for c in range(a, b + 1))
            i += 3
        else:
            out.add(spec[i])
            i += 1
    return out


def _cat(c: str) -> str:
    return unicodedata.category(c)


class RemoveStep(StepImpl):
    KIND = "remove"
    DEFAULTS = {
        "first_n": 0, "last_n": 0, "range_from": 0, "range_to": 0,
        "chars": "", "words": "",
        "crop": "none", "crop_text": "", "crop_text2": "", "crop_last": False, "crop_remove_delim": False,
        "digits": False, "letters": False, "symbols": False, "non_ascii": False, "accents": False,
        "leading_dots": False, "collapse_spaces": False, "trim": False,
    }

    def __init__(self, params, env, step_id):
        super().__init__(params, env, step_id)
        p = self.p
        one_of("remove", "crop", p["crop"], ("none", "before", "after", "between"))
        for k in ("first_n", "last_n"):
            if p[k] < 0:
                raise ParamError(f"remove: {k} must not be negative")
        if (p["range_from"] == 0) != (p["range_to"] == 0):
            raise ParamError("remove: a range needs both 'from' and 'to'")
        if p["crop"] != "none" and not p["crop_text"]:
            raise ParamError("remove: crop needs a text to look for")
        if p["crop"] == "between" and not p["crop_text2"]:
            raise ParamError("remove: crop between needs a second text")
        self.chars = parse_char_set(p["chars"])
        self.words = {w.casefold() for w in p["words"].split()}

    def is_identity(self) -> bool:
        p = self.p
        return (not p["first_n"] and not p["last_n"] and not p["range_from"] and not self.chars
                and not self.words and p["crop"] == "none"
                and not any(p[k] for k in ("digits", "letters", "symbols", "non_ascii", "accents",
                                           "leading_dots", "collapse_spaces", "trim")))

    def apply(self, row: Row) -> None:
        p = self.p
        s = row.stem
        removed: list[str] = []
        # 1. first n, last n, range: against the stem as it entered, removed together
        if p["first_n"] or p["last_n"] or p["range_from"]:
            g = graphemes(s)
            drop = set(range(min(p["first_n"], len(g))))
            drop.update(range(max(0, len(g) - p["last_n"]), len(g)))
            if p["range_from"]:
                a, b = range_slice(g, p["range_from"], p["range_to"])
                drop.update(range(a, b))
            removed.append("".join(g[i] for i in sorted(drop)))
            s = "".join(c for i, c in enumerate(g) if i not in drop)
        # 2. listed characters
        if self.chars:
            s = "".join(c for c in s if c not in self.chars)
        # 3. listed words (whole words, case-insensitive)
        if self.words:
            out, last = [], 0
            for a, b in word_spans(s):
                if s[a:b].casefold() in self.words:
                    out.append(s[last:a])
                    last = b
            out.append(s[last:])
            s = "".join(out)
        # 4. crop
        if p["crop"] != "none":
            s, cut = self._crop(s)
            if cut:
                removed.append(cut)
        if p["digits"]:
            s = "".join(c for c in s if _cat(c) != "Nd")
        if p["letters"]:
            s = "".join(c for c in s if not _cat(c).startswith("L"))
        if p["symbols"]:
            s = "".join(c for c in s if _cat(c)[0] not in "PS")
        if p["non_ascii"]:
            s = "".join(c for c in s if ord(c) < 0x80)
        if p["accents"]:
            s = unicodedata.normalize("NFC", "".join(c for c in unicodedata.normalize("NFD", s)
                                                       if _cat(c) != "Mn"))
        if p["leading_dots"]:
            s = s.lstrip(".")
        if p["collapse_spaces"]:
            s = re.sub(r"\s+", " ", s)
        if p["trim"]:
            s = s.strip()
        row.stem = s
        row.removed = "".join(removed)

    def _crop(self, s: str) -> tuple[str, str]:
        p = self.p
        t = p["crop_text"]
        if p["crop"] == "between":
            t2 = p["crop_text2"]
            out, cut, i = [], [], 0
            while True:
                a = s.find(t, i)
                if a < 0:
                    break
                b = s.find(t2, a + len(t))
                if b < 0:
                    break
                out.append(s[i:a])
                cut.append(s[a:b + len(t2)])
                i = b + len(t2)
            out.append(s[i:])
            return "".join(out), "".join(cut)
        idx = s.rfind(t) if p["crop_last"] else s.find(t)
        if idx < 0:
            return s, ""
        if p["crop"] == "before":
            keep_from = idx + len(t) if p["crop_remove_delim"] else idx
            return s[keep_from:], s[:keep_from]
        keep_to = idx if p["crop_remove_delim"] else idx + len(t)
        return s[:keep_to], s[keep_to:]

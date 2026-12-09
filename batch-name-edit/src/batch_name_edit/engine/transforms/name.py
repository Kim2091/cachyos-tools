"""Step 2: Name (PLAN §4.3)."""

from __future__ import annotations

import re
from datetime import datetime

from .. import tags
from .base import ParamError, Row, StepImpl, graphemes, one_of

_DIRECTIVES = {
    "Y": r"\d{4}", "y": r"\d{2}", "m": r"\d{1,2}", "d": r"\d{1,2}", "H": r"\d{1,2}",
    "M": r"\d{1,2}", "S": r"\d{1,2}", "b": r"[A-Za-z]{3}", "B": r"[A-Za-z]{3,9}", "j": r"\d{1,3}",
}
_AUTO_SEP = re.compile(r"(?<!\d)(\d{4})([-._])(\d{2})\2(\d{2})(?!\d)")
_AUTO_8 = re.compile(r"(?<!\d)(\d{4})(\d{2})(\d{2})(?!\d)")
_FIRST_NUM = re.compile(r"[0-9]+")


def _fmt_regex(fmt: str) -> re.Pattern:
    out = []
    i = 0
    while i < len(fmt):
        c = fmt[i]
        if c == "%":
            if i + 1 >= len(fmt):
                raise ParamError("name: the 'from' date format ends with a lone %")
            d = fmt[i + 1]
            if d == "%":
                out.append("%")
            elif d in _DIRECTIVES:
                out.append(_DIRECTIVES[d])
            else:
                raise ParamError(f"name: %{d} is not supported in the 'from' date format "
                                 f"(supported: {' '.join('%' + k for k in _DIRECTIVES)})")
            i += 2
            continue
        out.append(re.escape(c))
        i += 1
    return re.compile("(?<!\\d)" + "".join(out) + "(?!\\d)")


class NameStep(StepImpl):
    KIND = "name"
    DEFAULTS = {"mode": "keep", "text": "", "width": 0, "pad_char": "0", "from_format": "",
                "to_format": ""}

    def __init__(self, params, env, step_id):
        super().__init__(params, env, step_id)
        p = self.p
        one_of("name", "mode", p["mode"], ("keep", "remove", "fixed", "reverse", "pad", "redate"))
        if p["mode"] == "fixed":
            try:
                self.field = tags.compile_field(p["text"])
            except tags.TagError as e:
                raise ParamError(f"name: {e}") from None
            env.uses_dir_count |= self.field.uses_dir_count
        if p["mode"] == "pad":
            if not 0 <= p["width"] <= 255:
                raise ParamError("name: pad width must be 0-255")
            if len(graphemes(p["pad_char"])) != 1:
                raise ParamError("name: the pad character must be exactly one character")
        if p["mode"] == "redate":
            if not p["to_format"]:
                raise ParamError("name: reformat date needs a 'to' format")
            self.from_rx = _fmt_regex(p["from_format"]) if p["from_format"] else None

    def is_identity(self) -> bool:
        return self.p["mode"] == "keep" or (self.p["mode"] == "pad" and self.p["width"] == 0)

    def apply(self, row: Row) -> None:
        mode = self.p["mode"]
        if mode == "keep":
            return
        if mode == "remove":
            row.stem = ""
        elif mode == "fixed":
            row.stem = tags.evaluate(self.field, row, self.env, self.step_id + ".text")
        elif mode == "reverse":
            row.stem = "".join(reversed(graphemes(row.stem)))
        elif mode == "pad":
            m = _FIRST_NUM.search(row.stem)
            if m:
                digits = m.group(0)
                padded = self.p["pad_char"] * max(0, self.p["width"] - len(digits)) + digits
                row.stem = row.stem[:m.start()] + padded + row.stem[m.end():]
        elif mode == "redate":
            self._redate(row)

    def _redate(self, row: Row) -> None:
        s = row.stem
        dt = None
        span = None
        if self.from_rx is not None:
            for m in self.from_rx.finditer(s):
                try:
                    dt = datetime.strptime(m.group(0), self.p["from_format"])
                except ValueError:
                    continue
                span = m.span()
                break
        else:
            for rx in (_AUTO_SEP, _AUTO_8):
                for m in rx.finditer(s):
                    g = m.groups()
                    y, mo, d = (g[0], g[2], g[3]) if rx is _AUTO_SEP else g
                    try:
                        dt = datetime(int(y), int(mo), int(d))
                    except ValueError:
                        continue
                    span = m.span()
                    break
                if dt:
                    break
        if dt is None:
            row.info("NO_DATE_FOUND", "no date in the expected format was found; name kept")
            return
        row.stem = s[:span[0]] + dt.strftime(self.p["to_format"]) + s[span[1]:]

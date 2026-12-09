"""Step 11: Numbering (PLAN §4.3). Every selected row consumes a number, in visible order."""

from __future__ import annotations

from .base import ParamError, Row, RowError, StepImpl, clamp_index, graphemes, one_of

_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"
_ROMAN = ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"),
          (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"))


def to_base(v: int, base: int, pad: int) -> str:
    n = abs(v)
    s = ""
    while True:
        n, r = divmod(n, base)
        s = _DIGITS[r] + s
        if n == 0:
            break
    s = s.rjust(pad, "0")
    return "-" + s if v < 0 else s


def to_letters(v: int) -> str:
    if v < 1:
        raise RowError("NUMBER_OUT_OF_RANGE", f"letter numbering starts at 1 (this row would be {v})")
    s = ""
    while v > 0:
        v -= 1
        s = chr(97 + v % 26) + s
        v //= 26
    return s


def to_roman(v: int) -> str:
    if not 1 <= v <= 3999:
        raise RowError("NUMBER_OUT_OF_RANGE", f"Roman numerals cover 1-3999 (this row would be {v})")
    s = ""
    for value, sym in _ROMAN:
        while v >= value:
            s += sym
            v -= value
    return s


class NumberingStep(StepImpl):
    KIND = "numbering"
    batch = True
    DEFAULTS = {"mode": "none", "pos": 0, "start": 1, "step": 1, "pad": 0, "separator": "_",
                "type": "decimal", "base": 10, "case": "auto", "restart_per_folder": False,
                "restart_on_prefix": 0}

    def __init__(self, params, env, step_id):
        super().__init__(params, env, step_id)
        p = self.p
        one_of("numbering", "mode", p["mode"], ("none", "prefix", "suffix", "both", "insert"))
        one_of("numbering", "type", p["type"], ("decimal", "base", "letters", "roman"))
        one_of("numbering", "case", p["case"], ("auto", "lower", "upper"))
        if p["step"] == 0:
            raise ParamError("numbering: the step cannot be 0")
        if not 2 <= p["base"] <= 36:
            raise ParamError("numbering: the base must be 2-36")
        if not 0 <= p["pad"] <= 64:
            raise ParamError("numbering: padding must be 0-64")
        if p["restart_on_prefix"] < 0:
            raise ParamError("numbering: restart length must not be negative")
        if "/" in p["separator"]:
            raise ParamError("numbering: the separator cannot contain '/'")
        self.k = 0
        self.prev_dir = None
        self.prev_prefix = None

    def is_identity(self) -> bool:
        return self.p["mode"] == "none"

    def render(self, v: int) -> str:
        p = self.p
        t = p["type"]
        if t == "decimal":
            s = to_base(v, 10, p["pad"])
        elif t == "base":
            s = to_base(v, p["base"], p["pad"])
        elif t == "letters":
            s = to_letters(v)
        else:
            s = to_roman(v)
        case = p["case"]
        if case == "upper" or (case == "auto" and t == "roman"):
            s = s.upper()
        return s

    def apply(self, row: Row) -> None:
        p = self.p
        if p["mode"] == "none":
            return
        restart = False
        if p["restart_per_folder"] and self.prev_dir is not None and row.dir.id != self.prev_dir:
            restart = True
        if p["restart_on_prefix"]:
            pre = "".join(graphemes(row.stem)[:p["restart_on_prefix"]])
            if self.prev_prefix is not None and pre != self.prev_prefix:
                restart = True
            self.prev_prefix = pre
        self.prev_dir = row.dir.id
        if restart:
            self.k = 0
        v = p["start"] + p["step"] * self.k
        self.k += 1
        num = self.render(v)  # may raise RowError; the number is consumed either way
        sep = p["separator"]
        s = row.stem
        if p["mode"] == "prefix":
            row.stem = num + sep + s
        elif p["mode"] == "suffix":
            row.stem = s + sep + num
        elif p["mode"] == "both":
            row.stem = num + sep + s + sep + num
        else:
            g = graphemes(s)
            k = clamp_index(p["pos"], len(g))
            row.stem = "".join(g[:k]) + num + "".join(g[k:])

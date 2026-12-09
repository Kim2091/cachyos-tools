"""Step 9: Date (PLAN §4.3)."""

from __future__ import annotations

from ..tags import format_time
from .base import ParamError, Row, StepImpl, one_of

PRESETS = {
    "ymd": "%Y-%m-%d",
    "ymd_compact": "%Y%m%d",
    "ymd_time": "%Y-%m-%d_%H-%M-%S",
    "ymd_time_compact": "%Y%m%d_%H%M%S",
    "dmy": "%d-%m-%Y",
    "mdy": "%m-%d-%Y",
    "ym": "%Y-%m",
    "time": "%H-%M-%S",
}


class DateStep(StepImpl):
    KIND = "date"
    DEFAULTS = {"mode": "none", "source": "modified", "format": "ymd", "custom_format": "",
                "separator": "_", "offset_hours": 0.0, "zone": "local"}

    def __init__(self, params, env, step_id):
        super().__init__(params, env, step_id)
        p = self.p
        one_of("date", "mode", p["mode"], ("none", "prefix", "suffix"))
        one_of("date", "source", p["source"], ("modified", "accessed", "created", "now"))
        one_of("date", "format", p["format"], tuple(PRESETS) + ("custom",))
        one_of("date", "zone", p["zone"], ("local", "utc"))
        if p["format"] == "custom" and not p["custom_format"]:
            raise ParamError("date: a custom format is empty")
        if abs(p["offset_hours"]) > 24 * 366:
            raise ParamError("date: the offset is more than a year")
        self.fmt = p["custom_format"] if p["format"] == "custom" else PRESETS[p["format"]]

    def is_identity(self) -> bool:
        return self.p["mode"] == "none"

    def apply(self, row: Row) -> None:
        p = self.p
        if p["mode"] == "none":
            return
        e = row.entry
        ns = {"modified": e.mtime_ns, "accessed": e.atime_ns, "created": e.btime_ns,
              "now": self.env.ctx.now_ns}[p["source"]]
        if ns is None:
            row.info("NO_DATE", f"this item has no {p['source']} date on this filesystem; nothing added")
            return
        tz = "UTC" if p["zone"] == "utc" else self.env.ctx.tz
        d = format_time(ns, self.fmt, tz, p["offset_hours"])
        sep = p["separator"]
        row.stem = d + sep + row.stem if p["mode"] == "prefix" else row.stem + sep + d

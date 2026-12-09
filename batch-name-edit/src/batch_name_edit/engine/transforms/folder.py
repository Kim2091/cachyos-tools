"""Step 10: Folder name (PLAN §4.3). A folder row uses its parents, never its own name."""

from __future__ import annotations

import os

from .base import ParamError, Row, StepImpl, one_of


class FolderStep(StepImpl):
    KIND = "folder"
    DEFAULTS = {"mode": "none", "separator": "_", "levels": 1}

    def __init__(self, params, env, step_id):
        super().__init__(params, env, step_id)
        one_of("folder", "mode", self.p["mode"], ("none", "prefix", "suffix"))
        if self.p["levels"] == 0 or abs(self.p["levels"]) > 64:
            raise ParamError("folder: levels must be 1-64 or -1 to -64")

    def is_identity(self) -> bool:
        return self.p["mode"] == "none"

    def apply(self, row: Row) -> None:
        if self.p["mode"] == "none":
            return
        parts = [os.fsdecode(x) for x in row.dir.path.split(b"/") if x]  # outermost first
        lv = self.p["levels"]
        if lv > 0:
            chosen = parts[-lv:] if parts else []
        else:
            chosen = [parts[lv]] if len(parts) >= -lv else []
        sep = self.p["separator"]
        text = sep.join(chosen)
        if not text:
            return
        row.stem = text + sep + row.stem if self.p["mode"] == "prefix" else row.stem + sep + text

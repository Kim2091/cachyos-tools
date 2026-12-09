"""Step 12: Extension (PLAN §4.3). Folder rows have no extension unless the recipe option is on."""

from __future__ import annotations

from ..text import title_case
from .base import ParamError, Row, StepImpl, one_of


class ExtensionStep(StepImpl):
    KIND = "extension"
    DEFAULTS = {"mode": "same", "text": ""}

    def __init__(self, params, env, step_id):
        super().__init__(params, env, step_id)
        one_of("extension", "mode", self.p["mode"], ("same", "lower", "upper", "title", "fixed", "add", "remove"))
        if self.p["mode"] in ("fixed", "add"):
            t = self.p["text"].lstrip(".")
            if not t:
                raise ParamError("extension: the new extension is empty (use 'remove' to drop it)")
            if "/" in t:
                raise ParamError("extension: an extension cannot contain '/'")
            self.text = t

    def is_identity(self) -> bool:
        return self.p["mode"] == "same"

    def apply(self, row: Row) -> None:
        m = self.p["mode"]
        if m == "same" or (row.is_dir and not self.env.folder_extension):
            return
        if m == "lower" and row.ext is not None:
            row.ext = row.ext.lower()
        elif m == "upper" and row.ext is not None:
            row.ext = row.ext.upper()
        elif m == "title" and row.ext is not None:
            row.ext = title_case(row.ext)
        elif m == "fixed":
            row.ext = self.text
        elif m == "add":
            row.ext = self.text if row.ext is None else row.ext + "." + self.text
        elif m == "remove":
            row.ext = None

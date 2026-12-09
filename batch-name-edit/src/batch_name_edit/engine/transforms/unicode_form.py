"""Step 14: Unicode form (PLAN §4.3), on the whole name. Default keep: no implicit normalisation."""

from __future__ import annotations

import unicodedata

from .base import Row, StepImpl, one_of


class UnicodeFormStep(StepImpl):
    KIND = "unicode"
    DEFAULTS = {"form": "keep"}

    def __init__(self, params, env, step_id):
        super().__init__(params, env, step_id)
        one_of("unicode", "form", self.p["form"], ("keep", "NFC", "NFD"))

    def is_identity(self) -> bool:
        return self.p["form"] == "keep"

    def apply(self, row: Row) -> None:
        if self.p["form"] != "keep":
            row.set_name(unicodedata.normalize(self.p["form"], row.name), self.env)

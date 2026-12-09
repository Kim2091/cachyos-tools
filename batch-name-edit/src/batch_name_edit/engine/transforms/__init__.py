"""Transform steps (PLAN §4.2). Fixed v1 order; each kind at most once per recipe."""

from __future__ import annotations

from .add import AddStep
from .base import Env, ParamError, Row, RowError, StepImpl
from .case import CaseStep
from .date import DateStep
from .extension import ExtensionStep
from .folder import FolderStep
from .move import MoveStep
from .name import NameStep
from .numbering import NumberingStep
from .regex_step import RegexStep
from .remove import RemoveStep
from .replace import ReplaceStep
from .translate import TranslateStep
from .unicode_form import UnicodeFormStep

# step number (PLAN §4.2) -> implementation; 0 (pairs) and 15 (duplicate suffix) live in the pipeline
ORDER: tuple[type[StepImpl], ...] = (
    RegexStep, NameStep, ReplaceStep, TranslateStep, CaseStep, RemoveStep, MoveStep, AddStep,
    DateStep, FolderStep, NumberingStep, ExtensionStep, UnicodeFormStep,
)
KINDS: dict[str, type[StepImpl]] = {c.KIND: c for c in ORDER}
DUPSUFFIX_KIND = "dupsuffix"
ALL_KINDS = tuple(KINDS) + (DUPSUFFIX_KIND,)

__all__ = ["ALL_KINDS", "DUPSUFFIX_KIND", "Env", "KINDS", "ORDER", "ParamError", "Row", "RowError", "StepImpl"]

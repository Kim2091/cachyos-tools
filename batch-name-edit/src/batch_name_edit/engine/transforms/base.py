"""Shared pieces of the transform steps (PLAN §4)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from ..model import Diagnostic, DirRef, FileEntry, FrozenContext, Kind, Snapshot
from ..text import graphemes, join_name, split_name


class ParamError(ValueError):
    """The step's parameters are invalid: ERROR on every selected row, flagged on its card."""


class RowError(Exception):
    """This row cannot be computed (regex timeout, number out of range, ...)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class Env:
    ctx: FrozenContext
    snapshot: Snapshot
    tar_extension: bool = True
    folder_extension: bool = False
    uses_dir_count: bool = False


@dataclass
class Row:
    entry: FileEntry
    dir: DirRef
    snapshot: Snapshot
    index: int                 # 0-based among the selected rows, visible order
    stem: str
    ext: str | None
    orig_stem: str
    orig_ext: str | None
    removed: str = ""
    diags: list[Diagnostic] = field(default_factory=list)
    final: bool = False        # an imported pair decided the name

    @property
    def is_dir(self) -> bool:
        return self.entry.kind is Kind.DIR

    @property
    def name(self) -> str:
        return join_name(self.stem, self.ext)

    def set_name(self, text: str, env: Env) -> None:
        self.stem, self.ext = split_name(text, self.is_dir, env.tar_extension, env.folder_extension)

    def info(self, code: str, message: str) -> None:
        self.diags.append(Diagnostic("INFO", code, message))


def check_params(kind: str, params: Mapping[str, Any], defaults: Mapping[str, Any]) -> dict[str, Any]:
    """Strict: unknown keys and wrong types are ParamError. Returns defaults merged with params."""
    out = dict(defaults)
    for k, v in params.items():
        if k not in defaults:
            raise ParamError(f"{kind}: unknown setting {k!r}")
        d = defaults[k]
        if isinstance(d, bool):
            ok = isinstance(v, bool)
        elif isinstance(d, int):
            ok = isinstance(v, int) and not isinstance(v, bool)
        elif isinstance(d, float):
            ok = isinstance(v, (int, float)) and not isinstance(v, bool)
        elif isinstance(d, str):
            ok = isinstance(v, str)
        elif isinstance(d, (list, tuple)):
            ok = isinstance(v, (list, tuple))
        else:
            ok = True
        if not ok:
            raise ParamError(f"{kind}: setting {k!r} has the wrong type ({type(v).__name__})")
        out[k] = v
    return out


def one_of(kind: str, key: str, value: str, allowed: tuple[str, ...]) -> str:
    if value not in allowed:
        raise ParamError(f"{kind}: {key} must be one of {', '.join(allowed)} (got {value!r})")
    return value


def clamp_index(pos: int, length: int) -> int:
    """Graphemes before an insertion point: 0..length; negative counts from the end."""
    if pos < 0:
        pos = length + pos
    return max(0, min(length, pos))


def range_slice(g: list[str], start: int, end: int) -> tuple[int, int]:
    """1-based inclusive grapheme range -> python slice bounds, clamped; negatives from the end."""
    n = len(g)
    s = start if start > 0 else n + start + 1 if start < 0 else 1
    e = end if end > 0 else n + end + 1 if end < 0 else n
    s = max(1, min(n + 1, s))
    e = max(0, min(n, e))
    return s - 1, max(s - 1, e)


class StepImpl:
    """A compiled step. Subclasses validate params in __init__ (ParamError) and implement apply."""

    KIND = ""
    DEFAULTS: Mapping[str, Any] = {}
    batch = False   # True: apply() relies on visible order across rows (numbering)

    def __init__(self, params: Mapping[str, Any], env: Env, step_id: str):
        self.p = check_params(self.KIND, params, self.DEFAULTS)
        self.env = env
        self.step_id = step_id

    def is_identity(self) -> bool:
        return False

    def apply(self, row: Row) -> None:
        raise NotImplementedError


__all__ = ["Env", "ParamError", "Row", "RowError", "StepImpl", "check_params", "clamp_index",
           "graphemes", "one_of", "range_slice"]

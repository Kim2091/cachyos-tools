"""Recipe (de)serialisation and preset files (PLAN §7.6, P7).

Strict: a wrong schema, an unknown key, an unknown step or an invalid setting is a load
error. Files live only in ``$XDG_DATA_HOME/batch-name-edit/presets`` (asserted at runtime).
A preset never stores a folder or a selection.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

from .model import Recipe, Step
from .pipeline import KNOWN_OPTIONS, DupSuffix
from .transforms import ALL_KINDS, DUPSUFFIX_KIND, KINDS, Env, ParamError

SCHEMA = 1
_NAME = re.compile(r"^[^/\x00.][^/\x00]{0,99}$")


class PresetError(ValueError):
    pass


def recipe_to_dict(recipe: Recipe) -> dict[str, Any]:
    return {"schema": recipe.schema, "options": dict(recipe.options),
            "steps": [{"kind": s.kind, "enabled": s.enabled, "params": dict(s.params)} for s in recipe.steps]}


def validate_recipe(recipe: Recipe) -> None:
    """Every step's settings are checked by compiling it; raises PresetError."""
    for k, v in recipe.options.items():
        if k not in KNOWN_OPTIONS or not isinstance(v, bool):
            raise PresetError(f"unknown or invalid option {k!r}")
    seen = set()
    env = Env(ctx=None, snapshot=None)  # type: ignore[arg-type]  # params checks need no context
    for s in recipe.steps:
        if s.kind not in ALL_KINDS:
            raise PresetError(f"unknown step {s.kind!r}")
        if s.kind in seen:
            raise PresetError(f"the step {s.kind!r} appears twice")
        seen.add(s.kind)
        try:
            if s.kind == DUPSUFFIX_KIND:
                DupSuffix(s.params)
            else:
                KINDS[s.kind](s.params, env, s.kind)
        except ParamError as e:
            raise PresetError(str(e)) from None


def recipe_from_dict(d: Any) -> Recipe:
    if not isinstance(d, dict):
        raise PresetError("a preset must be a JSON object")
    if set(d) != {"schema", "options", "steps"}:
        extra = set(d) - {"schema", "options", "steps"}
        raise PresetError(f"unknown keys {sorted(extra)}" if extra else "missing keys")
    if d["schema"] != SCHEMA:
        raise PresetError(f"preset schema {d['schema']!r} is not supported (this version reads {SCHEMA})")
    if not isinstance(d["options"], dict) or not isinstance(d["steps"], list):
        raise PresetError("options must be an object and steps a list")
    steps = []
    for i, s in enumerate(d["steps"]):
        if not isinstance(s, dict) or set(s) != {"kind", "enabled", "params"}:
            raise PresetError(f"step {i + 1}: expected kind, enabled and params")
        if not isinstance(s["kind"], str) or not isinstance(s["enabled"], bool) or not isinstance(s["params"], dict):
            raise PresetError(f"step {i + 1}: wrong types")
        steps.append(Step(s["kind"], s["enabled"], s["params"]))
    r = Recipe(tuple(steps), d["options"], SCHEMA)
    validate_recipe(r)
    return r


def dumps(recipe: Recipe) -> str:
    validate_recipe(recipe)
    return json.dumps(recipe_to_dict(recipe), indent=2, ensure_ascii=False, sort_keys=True) + "\n"


def loads(text: str) -> Recipe:
    try:
        d = json.loads(text)
    except json.JSONDecodeError as e:
        raise PresetError(f"not valid JSON: {e}") from None
    return recipe_from_dict(d)


# --- files ----------------------------------------------------------------------------------


def presets_dir() -> bytes:
    v = os.environ.get("XDG_DATA_HOME")
    base = v if v and os.path.isabs(v) else os.path.expanduser("~/.local/share")
    return os.fsencode(os.path.join(base, "batch-name-edit", "presets"))


def _path_for(name: str) -> bytes:
    if not _NAME.match(name):
        raise PresetError("a preset name must be 1-100 characters, not start with '.', and not contain '/'")
    d = presets_dir()
    p = os.path.join(d, os.fsencode(name) + b".json")
    # runtime assertion (PLAN §3.1): writers only touch the app's own XDG directories
    if os.path.dirname(p) != d or not d.endswith(b"/batch-name-edit/presets"):
        raise AssertionError("preset path escaped the presets folder")
    return p


def list_presets() -> list[str]:
    try:
        names = os.listdir(presets_dir())
    except FileNotFoundError:
        return []
    return sorted(os.fsdecode(n[:-5]) for n in names if n.endswith(b".json") and not n.startswith(b"."))


def save(name: str, recipe: Recipe, overwrite: bool = False) -> bytes:
    """Explicit Save / Save as only. Without ``overwrite`` an existing preset is never replaced."""
    text = dumps(recipe).encode("utf-8")
    p = _path_for(name)
    os.makedirs(presets_dir(), mode=0o700, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC | (os.O_TRUNC if overwrite else os.O_EXCL)
    try:
        fd = os.open(p, flags, 0o600)
    except FileExistsError:
        raise PresetError(f"a preset named {name!r} already exists") from None
    try:
        view = memoryview(text)
        while view:
            n = os.write(fd, view)
            view = view[n:]
        os.fsync(fd)
    finally:
        os.close(fd)
    return p


def load(name: str) -> Recipe:
    p = _path_for(name)
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        chunks = []
        while True:
            b = os.read(fd, 65536)
            if not b:
                break
            chunks.append(b)
            if sum(map(len, chunks)) > 1 << 20:
                raise PresetError("preset file is larger than 1 MiB")
    finally:
        os.close(fd)
    try:
        return loads(b"".join(chunks).decode("utf-8"))
    except UnicodeDecodeError:
        raise PresetError("preset file is not UTF-8") from None

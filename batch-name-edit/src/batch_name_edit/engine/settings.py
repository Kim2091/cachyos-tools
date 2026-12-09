"""Window settings (PLAN §7.6): ``$XDG_CONFIG_HOME/batch-name-edit/settings.json``.

Our own file only, written atomically: a temporary file next to it, fsynced, then moved over
it with os.replace, and the folder fsynced. Both names are fixed and asserted at run time
(the structural checker allows os.replace in this module only). A damaged or unknown file is
never an error: the defaults apply and the next save replaces it. Settings never hold a
selection or a recipe (presets do that, explicitly).
"""

from __future__ import annotations

import copy
import json
import os
from typing import Any

NAME = b"settings.json"
TMP = b"settings.json.tmp"
MAX_BYTES = 1 << 20
RECENT_MAX = 20

DEFAULTS: dict[str, Any] = {
    "schema": 1,
    "geometry": "",                 # window geometry (hex of Qt's saveGeometry)
    "state": "",                    # dock / toolbar state (hex of Qt's saveState)
    "split": [],                    # list / steps splitter sizes
    "columns": [],                  # list column widths
    "recent_enabled": True,
    "steps_layout": "pages",        # "pages": one step at a time; "all": every step at once
    "recent": {"mask": [], "path": []},
}


def config_dir() -> bytes:
    v = os.environ.get("XDG_CONFIG_HOME")
    base = v if v and os.path.isabs(v) else os.path.expanduser("~/.config")
    return os.fsencode(os.path.join(base, "batch-name-edit"))


def _paths() -> tuple[bytes, bytes, bytes]:
    d = config_dir()
    p, t = os.path.join(d, NAME), os.path.join(d, TMP)
    # runtime assertion (PLAN §3.1): this module only ever touches these two names
    if not d.endswith(b"/batch-name-edit") or os.path.dirname(p) != d or os.path.dirname(t) != d:
        raise AssertionError("settings path escaped the settings folder")
    return d, p, t


def _clean(raw: Any) -> dict[str, Any]:
    """Defaults overlaid with whatever in ``raw`` has the right type; everything else ignored."""
    out = copy.deepcopy(DEFAULTS)
    if not isinstance(raw, dict) or raw.get("schema") != 1:
        return out
    for k in ("geometry", "state"):
        if isinstance(raw.get(k), str):
            out[k] = raw[k]
    for k in ("split", "columns"):
        v = raw.get(k)
        if isinstance(v, list) and all(isinstance(x, int) and not isinstance(x, bool) and 0 <= x < 100_000 for x in v):
            out[k] = v[:64]
    if isinstance(raw.get("recent_enabled"), bool):
        out["recent_enabled"] = raw["recent_enabled"]
    if raw.get("steps_layout") in ("pages", "all"):
        out["steps_layout"] = raw["steps_layout"]
    rec = raw.get("recent")
    if isinstance(rec, dict):
        for field in out["recent"]:
            v = rec.get(field)
            if isinstance(v, list):
                out["recent"][field] = [x for x in v if isinstance(x, str) and len(x) < 4096][:RECENT_MAX]
    return out


def load() -> dict[str, Any]:
    _, p, _ = _paths()
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return copy.deepcopy(DEFAULTS)
    try:
        data = os.read(fd, MAX_BYTES + 1)
    except OSError:
        data = b""
    finally:
        os.close(fd)
    if len(data) > MAX_BYTES:
        return copy.deepcopy(DEFAULTS)
    try:
        return _clean(json.loads(data.decode("utf-8")))
    except (UnicodeDecodeError, ValueError):
        return copy.deepcopy(DEFAULTS)


def save(settings: dict[str, Any]) -> None:
    d, p, t = _paths()
    text = (json.dumps(_clean(settings), indent=1, sort_keys=True) + "\n").encode("utf-8")
    os.makedirs(d, mode=0o700, exist_ok=True)
    fd = os.open(t, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        view = memoryview(text)
        while view:
            view = view[os.write(fd, view):]
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(t, p)
    dfd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def remember(settings: dict[str, Any], field: str, value: str) -> None:
    """Put ``value`` first in a recent list (when recent entries are on)."""
    if not settings.get("recent_enabled") or not value or field not in settings["recent"]:
        return
    lst = [x for x in settings["recent"][field] if x != value]
    settings["recent"][field] = [value] + lst[: RECENT_MAX - 1]

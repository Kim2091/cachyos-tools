"""Tags in text fields (PLAN §4.4): ``<tag>``, ``<tag:arg>``, ``<tag|filter:arg|...>``; ``<<`` is a literal ``<``.

A field is parsed once (``compile_field``); errors are ``TagError`` and make the owning step
invalid on every row. Unknown tags are never passed through as text.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from .text import graphemes, title_case

if TYPE_CHECKING:
    from .transforms.base import Env, Row


class TagError(ValueError):
    pass


TAGS_NO_ARG = {"name", "origname", "ext", "counter", "folder", "size", "count", "clip", "removed", "uuid"}
TAGS_OPT_ARG = {"mtime", "now"}                   # strftime format, default %Y-%m-%d
TAGS_N_ARG = {"rand", "randnum", "randchar"}      # N in 1..64
FILTERS = {"upper": 0, "lower": 0, "title": 0, "trim": 0, "sub": (1, 2), "pad": (1, 2),
           "replace": (2, 2), "default": (1, 1)}

_ALNUM = "abcdefghijklmnopqrstuvwxyz0123456789"
_DIGITS = "0123456789"
_LETTERS = "abcdefghijklmnopqrstuvwxyz"


@dataclass(frozen=True)
class Tag:
    name: str
    arg: str | None
    filters: tuple[tuple[str, tuple[str, ...]], ...]
    index: int                      # position among the field's tags (random-tag input)


@dataclass(frozen=True)
class Field:
    parts: tuple[str | Tag, ...]

    @property
    def is_plain(self) -> bool:
        return all(isinstance(p, str) for p in self.parts)

    @property
    def uses_dir_count(self) -> bool:
        return any(isinstance(p, Tag) and p.name == "count" for p in self.parts)

    @property
    def uses_clipboard(self) -> bool:
        return any(isinstance(p, Tag) and p.name == "clip" for p in self.parts)


def _int(s: str, what: str) -> int:
    try:
        return int(s)
    except ValueError:
        raise TagError(f"{what}: {s!r} is not a whole number") from None


def _parse_tag(body: str, index: int) -> Tag:
    segs = body.split("|")
    head, filters = segs[0], segs[1:]
    name, sep, arg = head.partition(":")
    name = name.strip()
    arg_v: str | None = arg if sep else None
    if name in TAGS_NO_ARG:
        if arg_v is not None:
            raise TagError(f"<{name}> takes no argument")
    elif name in TAGS_OPT_ARG:
        if arg_v == "":
            raise TagError(f"<{name}:> needs a date format, or leave out the colon")
    elif name in TAGS_N_ARG:
        if arg_v is None:
            raise TagError(f"<{name}:N> needs a length N (1-64)")
        n = _int(arg_v, f"<{name}>")
        if not 1 <= n <= 64:
            raise TagError(f"<{name}:{n}>: N must be 1-64")
    else:
        raise TagError(f"unknown tag <{name}>")
    parsed = []
    for f in filters:
        fname, *fargs = f.split(":")
        if fname not in FILTERS:
            raise TagError(f"unknown filter {fname!r} in <{body}>")
        spec = FILTERS[fname]
        lo, hi = (0, 0) if spec == 0 else spec
        if not lo <= len(fargs) <= hi:
            raise TagError(f"filter {fname!r} takes {lo}-{hi} argument(s)" if lo != hi else
                           f"filter {fname!r} takes {lo} argument(s)")
        if fname == "sub":
            _int(fargs[0], "sub start")
            if len(fargs) > 1:
                if _int(fargs[1], "sub length") < 0:
                    raise TagError("sub length must not be negative")
        if fname == "pad":
            w = _int(fargs[0], "pad width")
            if not 0 <= w <= 255:
                raise TagError("pad width must be 0-255")
            if len(fargs) > 1 and len(graphemes(fargs[1])) != 1:
                raise TagError("pad character must be exactly one character")
        parsed.append((fname, tuple(fargs)))
    return Tag(name, arg_v, tuple(parsed), index)


def compile_field(text: str) -> Field:
    parts: list[str | Tag] = []
    buf = []
    i, n = 0, len(text)
    tag_index = 0
    while i < n:
        c = text[i]
        if c == "<":
            if i + 1 < n and text[i + 1] == "<":
                buf.append("<")
                i += 2
                continue
            j = text.find(">", i + 1)
            if j < 0:
                raise TagError("a '<' starts a tag that is never closed with '>' (write << for a literal <)")
            body = text[i + 1:j]
            if "<" in body:
                raise TagError(f"'<' inside a tag: <{body}>")
            if buf:
                parts.append("".join(buf))
                buf = []
            parts.append(_parse_tag(body, tag_index))
            tag_index += 1
            i = j + 1
            continue
        buf.append(c)
        i += 1
    if buf:
        parts.append("".join(buf))
    return Field(tuple(parts))


# --- evaluation -----------------------------------------------------------------------------


def format_time(ns: int, fmt: str, tz: str, offset_hours: float = 0) -> str:
    dt = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=ns // 1000)
    dt += timedelta(hours=offset_hours)
    zone = timezone.utc if tz == "UTC" else ZoneInfo(tz)
    return dt.astimezone(zone).strftime(fmt)


def random_bytes(seed: bytes, entry_path: bytes, field_id: str, tag_index: int, n: int) -> bytes:
    out = b""
    block = 0
    while len(out) < n:
        msg = b"\0".join([entry_path, field_id.encode(), str(tag_index).encode(), str(block).encode()])
        out += hmac.new(seed, msg, hashlib.sha256).digest()
        block += 1
    return out[:n]


def _rand_text(raw: bytes, alphabet: str) -> str:
    return "".join(alphabet[b % len(alphabet)] for b in raw)


def _apply_filter(v: str, fname: str, args: tuple[str, ...]) -> str:
    if fname == "upper":
        return v.upper()
    if fname == "lower":
        return v.lower()
    if fname == "title":
        return title_case(v)
    if fname == "trim":
        return v.strip()
    if fname == "sub":
        g = graphemes(v)
        start = int(args[0])
        if start > 0:
            s = start - 1
        elif start < 0:
            s = max(0, len(g) + start)
        else:
            s = 0
        e = len(g) if len(args) < 2 else s + int(args[1])
        return "".join(g[s:e])
    if fname == "pad":
        width = int(args[0])
        ch = args[1] if len(args) > 1 else "0"
        g = len(graphemes(v))
        return ch * max(0, width - g) + v
    if fname == "replace":
        return v.replace(args[0], args[1]) if args[0] else v
    if fname == "default":
        return v if v else args[0]
    raise AssertionError(fname)


def tag_value(tag: Tag, row: "Row", env: "Env", field_id: str) -> str:
    e = row.entry
    nm = tag.name
    if nm == "name":
        v = row.stem
    elif nm == "origname":
        v = row.orig_stem
    elif nm == "ext":
        v = row.ext or ""
    elif nm == "counter":
        v = str(row.index + 1)
    elif nm == "folder":
        v = os.fsdecode(os.path.basename(row.dir.path))
    elif nm == "size":
        v = str(e.size)
    elif nm == "count":
        v = str(len(row.dir.listing))
    elif nm == "mtime":
        v = format_time(e.mtime_ns, tag.arg or "%Y-%m-%d", env.ctx.tz)
    elif nm == "now":
        v = format_time(env.ctx.now_ns, tag.arg or "%Y-%m-%d", env.ctx.tz)
    elif nm == "clip":
        if env.ctx.clipboard is None:
            from .transforms.base import RowError
            raise RowError("NO_CLIPBOARD", "<clip> is used but no clipboard text was captured")
        v = env.ctx.clipboard
    elif nm == "removed":
        v = row.removed
    else:
        path = row.snapshot.path_of(e)
        if nm == "uuid":
            raw = bytearray(random_bytes(env.ctx.rng_seed, path, field_id, tag.index, 16))
            raw[6] = (raw[6] & 0x0F) | 0x40
            raw[8] = (raw[8] & 0x3F) | 0x80
            h = raw.hex()
            v = f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"
        else:
            n = int(tag.arg)  # validated at compile time
            raw = random_bytes(env.ctx.rng_seed, path, field_id, tag.index, n)
            alphabet = {"rand": _ALNUM, "randnum": _DIGITS, "randchar": _LETTERS}[nm]
            v = _rand_text(raw, alphabet)
    for fname, args in tag.filters:
        v = _apply_filter(v, fname, args)
    return v


def evaluate(field: Field, row: "Row", env: "Env", field_id: str) -> str:
    if field.is_plain:
        return "".join(field.parts)  # type: ignore[arg-type]
    out = []
    for p in field.parts:
        out.append(p if isinstance(p, str) else tag_value(p, row, env, field_id))
    return "".join(out)

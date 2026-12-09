"""Regex replacement templates (PLAN §4.3 step 1).

Syntax: ``\\1``-``\\9``, ``$1``-``$9``, ``${n}`` / ``${name}``, case switches ``\\U \\L \\E``
(until changed) and ``\\u \\l`` (next character only), ``\\\\`` and ``\\$`` and ``$$`` for literals.
A lone ``$`` not followed by a digit, ``{`` or ``$`` is literal. Any other backslash escape is
an error. Parsed once into tokens, expanded per match.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..text import graphemes


class TemplateError(ValueError):
    pass


@dataclass(frozen=True)
class Lit:
    text: str


@dataclass(frozen=True)
class Ref:
    group: int | str


@dataclass(frozen=True)
class CaseOp:
    op: str  # U L E u l


Token = Lit | Ref | CaseOp


def parse(template: str) -> tuple[Token, ...]:
    toks: list[Token] = []
    buf: list[str] = []

    def flush():
        if buf:
            toks.append(Lit("".join(buf)))
            buf.clear()

    i, n = 0, len(template)
    while i < n:
        c = template[i]
        if c == "\\":
            if i + 1 >= n:
                raise TemplateError("the replacement ends with a lone backslash (write \\\\ for one)")
            d = template[i + 1]
            if d in "\\$":
                buf.append(d)
            elif d in "123456789":
                flush()
                toks.append(Ref(int(d)))
            elif d in "ULEul":
                flush()
                toks.append(CaseOp(d))
            elif d == "0":
                raise TemplateError("\\0 is not a group; use \\1-\\9")
            else:
                raise TemplateError(f"unknown escape \\{d} in the replacement")
            i += 2
            continue
        if c == "$" and i + 1 < n:
            d = template[i + 1]
            if d == "$":
                buf.append("$")
                i += 2
                continue
            if d in "123456789":
                flush()
                toks.append(Ref(int(d)))
                i += 2
                continue
            if d == "{":
                j = template.find("}", i + 2)
                if j < 0:
                    raise TemplateError("'${' is never closed with '}'")
                name = template[i + 2:j]
                if not name:
                    raise TemplateError("empty group name in ${}")
                flush()
                if name.isdigit():
                    toks.append(Ref(int(name)))
                elif name.isidentifier():
                    toks.append(Ref(name))
                else:
                    raise TemplateError(f"bad group name ${{{name}}}")
                i = j + 1
                continue
        buf.append(c)
        i += 1
    flush()
    return tuple(toks)


def check_refs(tokens: tuple[Token, ...], groups: int, groupindex: dict[str, int]) -> None:
    for t in tokens:
        if isinstance(t, Ref):
            if isinstance(t.group, int):
                if t.group == 0 or t.group > groups:
                    raise TemplateError(f"the replacement uses group {t.group} but the pattern has {groups}")
            elif t.group not in groupindex:
                raise TemplateError(f"the replacement uses group {t.group!r}, which the pattern does not define")


def _case(text: str, mode: str | None) -> str:
    if mode == "U":
        return text.upper()
    if mode == "L":
        return text.lower()
    return text


def expand(tokens: tuple[Token, ...], match) -> str:
    out: list[str] = []
    mode: str | None = None
    once: str | None = None
    for t in tokens:
        if isinstance(t, CaseOp):
            if t.op in "UL":
                mode = t.op
            elif t.op == "E":
                mode = None
            else:
                once = t.op
            continue
        text = t.text if isinstance(t, Lit) else (match.group(t.group) or "")
        text = _case(text, mode)
        if once and text:
            g = graphemes(text)
            g[0] = g[0].upper() if once == "u" else g[0].lower()
            text = "".join(g)
            once = None
        out.append(text)
    return "".join(out)

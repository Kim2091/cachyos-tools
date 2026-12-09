"""Text helpers: graphemes, natural sort (PLAN §4.1)."""

from __future__ import annotations

import re
import unicodedata

import regex

_GRAPHEME = regex.compile(r"\X")
_NUM = re.compile(r"(\d+)")


def graphemes(text: str) -> list[str]:
    return _GRAPHEME.findall(text)


def natural_key(text: str) -> tuple:
    """Sort key: case-insensitive, digit runs compared as numbers, ties broken by exact text."""
    parts = _NUM.split(text)
    key = []
    for i, p in enumerate(parts):
        if i % 2:
            key.append((1, int(p), len(p)))
        else:
            key.append((0, p.casefold(), 0))
    return (tuple(key), text)


# --- extension rule (PLAN §4.1) -------------------------------------------------------------

_MAX_EXT = 20


def split_name(text: str, is_dir: bool = False, tar: bool = True, folder_ext: bool = False) -> tuple[str, str | None]:
    """(stem, extension without dot or None).

    The extension is the text after the last dot, if that dot is not the first character and
    the text is 1-20 graphemes with no whitespace. ``tar.<x>`` is one extension when a
    non-empty stem that is not just a dot remains.
    """
    if is_dir and not folder_ext:
        return text, None
    i = text.rfind(".")
    if i <= 0:
        return text, None
    ext = text[i + 1:]
    # a grapheme is at least one character: only longer texts need counting
    if not ext or any(c.isspace() for c in ext) or (len(ext) > _MAX_EXT and len(graphemes(ext)) > _MAX_EXT):
        return text, None
    stem = text[:i]
    if tar:
        j = stem.rfind(".")
        if j >= 0 and stem[j + 1:].lower() == "tar":
            rest = stem[:j]
            if rest and rest != ".":
                return rest, stem[j + 1:] + "." + ext
    return stem, ext


def join_name(stem: str, ext: str | None) -> str:
    return stem if ext is None else stem + "." + ext


# --- case helpers (PLAN §4.3 step 5) --------------------------------------------------------

_APOSTROPHES = "'’"


def _is_wordish(c: str) -> bool:
    """Letters, digits, apostrophes and combining marks continue a word."""
    if c.isalnum() or c in _APOSTROPHES:
        return True
    return unicodedata.category(c).startswith("M")


def title_case(text: str) -> str:
    """A word starts at a letter preceded by start-of-text or by something that is not a
    letter, digit, apostrophe or combining mark. Word starts are upper, the rest lower."""
    out = []
    prev_wordish = False
    for c in text:
        if c.isalpha() and not prev_wordish:
            out.append(c.upper())
        else:
            out.append(c.lower())
        prev_wordish = _is_wordish(c)
    return "".join(out)


_SENT_END = re.compile(r"[.!?]\s")


def sentence_case(text: str) -> str:
    low = text.lower()
    out = []
    upper_next = True
    i = 0
    n = len(low)
    while i < n:
        c = low[i]
        if upper_next and c.isalpha():
            out.append(c.upper())
            upper_next = False
        else:
            out.append(c)
        if c in ".!?" and i + 1 < n and low[i + 1].isspace():
            upper_next = True
        i += 1
    return "".join(out)


def word_spans(text: str) -> list[tuple[int, int]]:
    """Maximal runs of word characters (letters, digits, apostrophes, marks)."""
    spans = []
    start = None
    for i, c in enumerate(text):
        if _is_wordish(c):
            if start is None:
                start = i
        elif start is not None:
            spans.append((start, i))
            start = None
    if start is not None:
        spans.append((start, len(text)))
    return spans

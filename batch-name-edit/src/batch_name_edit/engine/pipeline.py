"""Recipe + snapshot + context + selection -> Preview (PLAN §4).

The preview is a pure function of its four inputs (P10): no clock, no disk, no randomness
beyond ``ctx.rng_seed``. Validation (§5.2) is applied on top in M3.
"""

from __future__ import annotations

import os
from typing import Mapping

from .fsinfo import name_key
from .model import Diagnostic, FrozenContext, Preview, PreviewRow, Recipe, Selection, Snapshot, preview_id
from .text import split_name
from .transforms import ALL_KINDS, DUPSUFFIX_KIND, KINDS, ORDER, Env, ParamError, Row, RowError
from .transforms.base import check_params

KNOWN_OPTIONS = {"tar_extension": True, "folder_extension": False}
DUP_LIMIT = 9999


class DupSuffix:
    DEFAULTS = {"format": "{name}_{n}", "number_all": False}

    def __init__(self, params: Mapping):
        self.p = check_params("duplicate suffix", params, self.DEFAULTS)
        f = self.p["format"]
        if f.count("{name}") != 1 or f.count("{n}") != 1:
            raise ParamError("duplicate suffix: the format must contain {name} and {n} once each")
        if "/" in f:
            raise ParamError("duplicate suffix: the format cannot contain '/'")

    def make(self, stem: str, ext: str | None, n: int) -> str:
        s = self.p["format"].replace("{n}", "\0N\0").replace("{name}", stem).replace("\0N\0", str(n))
        return s if ext is None else s + "." + ext


def _compile(recipe: Recipe, env: Env) -> tuple[list, DupSuffix | None, list[str]]:
    errors: list[str] = []
    for k in recipe.options:
        if k not in KNOWN_OPTIONS:
            errors.append(f"unknown recipe option {k!r}")
    impls = []
    dup = None
    seen: set[str] = set()
    for st in recipe.steps:
        if st.kind not in ALL_KINDS:
            errors.append(f"unknown step {st.kind!r}")
            continue
        if st.kind in seen:
            errors.append(f"the step {st.kind!r} appears twice")
            continue
        seen.add(st.kind)
        if not st.enabled:
            continue
        try:
            if st.kind == DUPSUFFIX_KIND:
                dup = DupSuffix(st.params)
            else:
                impl = KINDS[st.kind](st.params, env, st.kind)
                if not impl.is_identity():
                    impls.append(impl)
        except ParamError as e:
            errors.append(str(e))
    impls.sort(key=lambda i: ORDER.index(type(i)))
    return impls, dup, errors


def evaluate(snapshot: Snapshot, recipe: Recipe, ctx: FrozenContext, selection: Selection,
             trace_id: int | None = None, trace: list | None = None) -> Preview:
    """``trace_id``/``trace``: for that entry, append (step kind, name after the step) for every
    step that ran, in order ("Why this name?"). It records inside the same loop, so numbering
    and tags see exactly what the preview sees."""
    if len(set(selection)) != len(selection) or any(not 0 <= i < len(snapshot.entries) for i in selection):
        raise ValueError("selection must be distinct entry ids of this snapshot")
    env = Env(ctx, snapshot, bool(recipe.option("tar_extension", True)),
              bool(recipe.option("folder_extension", False)))
    impls, dup, errors = _compile(recipe, env)
    batch_diags = [Diagnostic("ERROR", "STEP_INVALID", m) for m in errors]

    rows: list[Row] = []
    texts: list[str] = []
    for idx, eid in enumerate(selection):
        e = snapshot.entries[eid]
        d = snapshot.dirs[e.dir_id]
        stem, ext = split_name(e.text, e.kind.value == "dir", env.tar_extension, env.folder_extension)
        row = Row(e, d, snapshot, idx, stem, ext, stem, ext)
        rows.append(row)
        if errors:
            row.diags.extend(Diagnostic("ERROR", "STEP_INVALID", m) for m in errors)
            texts.append(e.text)
            continue
        tracing = trace is not None and eid == trace_id
        if tracing:
            trace.append(("start", row.name))
        pair = ctx.pairs.get(snapshot.path_of(e)) if ctx.pairs else None
        if pair is not None:
            row.final = True
            row.set_name(os.fsdecode(pair), env)
            texts.append(row.name)
            if tracing:
                trace.append(("pairs", row.name))
            continue
        failed = False
        for impl in impls:
            if failed:
                if impl.batch:  # keep numbering consistent: every selected row consumes a number
                    try:
                        impl.apply(row)
                    except RowError:
                        pass
                continue
            try:
                impl.apply(row)
            except RowError as err:
                row.diags.append(Diagnostic("ERROR", err.code, err.message))
                failed = True
            if tracing:
                trace.append((impl.KIND, row.name if not failed else "error: " + row.diags[-1].message))
        texts.append(e.text if failed else row.name)

    adjusted = [False] * len(rows)
    if dup is not None and not errors:
        _dup_suffix(rows, texts, adjusted, dup, env)
        if trace is not None and trace_id in selection:
            k = list(selection).index(trace_id)
            if adjusted[k]:
                trace.append((DUPSUFFIX_KIND, texts[k]))

    out = []
    for row, text, adj in zip(rows, texts, adjusted):
        e = row.entry
        diags = list(row.diags)
        try:
            new_bytes = os.fsencode(text)
        except UnicodeEncodeError:
            diags.append(Diagnostic("ERROR", "NAME_NOT_ENCODABLE",
                                    "the new name contains characters that cannot be stored"))
            new_bytes, text = e.name, e.text
        changed = new_bytes != e.name
        if changed:
            try:
                e.name.decode("utf-8")
            except UnicodeDecodeError:
                diags.append(Diagnostic("ACK", "NON_UTF8_NAME",
                                        "the current name is not valid UTF-8; its bytes are kept exactly"))
        if adj:
            diags.append(Diagnostic("INFO", "ADJUSTED", "a number was added to avoid a duplicate name"))
        out.append(PreviewRow(e.id, text, new_bytes, changed, tuple(diags), adj))

    return Preview(preview_id(snapshot.snapshot_id, recipe, ctx, selection), snapshot.snapshot_id,
                   tuple(selection), tuple(out), tuple(batch_diags), env.uses_dir_count)


def _dup_suffix(rows: list[Row], texts: list[str], adjusted: list[bool], dup: DupSuffix, env: Env) -> None:
    """PLAN §4.3 step 15: reserve first, then assign in visible order, per directory."""
    by_dir: dict[int, list[int]] = {}
    for i, r in enumerate(rows):
        by_dir.setdefault(r.dir.id, []).append(i)
    for dir_id, idxs in by_dir.items():
        d = rows[idxs[0]].dir
        rule = d.key_rule
        key = lambda b: name_key(b, rule)  # noqa: E731
        new_b: dict[int, bytes] = {}
        for i in idxs:
            if any(x.severity == "ERROR" for x in rows[i].diags):
                continue
            try:
                b = os.fsencode(texts[i])
            except UnicodeEncodeError:
                continue
            if b != rows[i].entry.name:
                new_b[i] = b
        changed_old = {rows[i].entry.name for i in new_b}
        reserved = {key(n) for n in d.listing if n not in changed_old}
        staying = set(reserved)
        counts: dict = {}
        for i in new_b:
            k = key(new_b[i])
            counts[k] = counts.get(k, 0) + 1
        colliding = [i for i in idxs if i in new_b and (key(new_b[i]) in staying or counts[key(new_b[i])] > 1)]
        reserved |= {key(new_b[i]) for i in new_b if i not in colliding}
        for i in colliding:
            k = key(new_b[i])
            if not dup.p["number_all"] and k not in reserved:
                reserved.add(k)
                continue
            r = rows[i]
            stem, ext = split_name(texts[i], r.is_dir, env.tar_extension, env.folder_extension)
            for n in range(1, DUP_LIMIT + 1):
                cand = dup.make(stem, ext, n)
                try:
                    kc = key(os.fsencode(cand))
                except UnicodeEncodeError:
                    break
                if kc not in reserved:
                    reserved.add(kc)
                    texts[i] = cand
                    adjusted[i] = True
                    break
            else:
                r.diags.append(Diagnostic("ERROR", "DUPLICATE_LIMIT",
                                          f"no free numbered name up to {DUP_LIMIT}"))

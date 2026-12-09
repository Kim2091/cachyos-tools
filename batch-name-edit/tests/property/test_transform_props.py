"""Property tests for transforms, presets and the duplicate-suffix step (PLAN §6.1, P7, P9, P10)."""
import os

from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from batch_name_edit.engine import presets
from batch_name_edit.engine.fsinfo import name_key
from batch_name_edit.engine.model import CaseRule, Kind, Recipe, Step
from batch_name_edit.engine.pipeline import evaluate
from batch_name_edit.engine.text import graphemes
from helpers import ctx, snapshot

SET = settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])

# names: arbitrary text (incl. combining marks, emoji, RTL) or raw non-UTF-8 bytes; never '/', NUL, '.', '..'
_text_names = st.text(st.characters(blacklist_characters="/\x00", blacklist_categories=("Cs",)),
                      min_size=1, max_size=24)
_byte_names = st.binary(min_size=1, max_size=16).filter(lambda b: b"/" not in b and b"\0" not in b)
names = st.one_of(_text_names.map(os.fsencode), _byte_names).filter(lambda b: b not in (b".", b".."))

TXT = st.text(max_size=6)
SMALLINT = st.integers(-30, 30)

STEP_PARAMS = {
    "regex": st.fixed_dictionaries({"pattern": st.sampled_from(["a", r"(\w)(\w)", "^.", r"\d+", "x*"]),
                                    "replacement": st.sampled_from(["", r"\2\1", r"\U\1", "$1-", "z"]),
                                    "mode": st.sampled_from(["all", "first", "whole"])})
              .filter(lambda p: not ("\\2" in p["replacement"] and "(\\w)(\\w)" not in p["pattern"])
                      and not (("1" in p["replacement"]) and "(" not in p["pattern"])),
    "name": st.one_of(st.fixed_dictionaries({"mode": st.sampled_from(["keep", "remove", "reverse"])}),
                      st.fixed_dictionaries({"mode": st.just("pad"), "width": st.integers(0, 8)})),
    "replace": st.fixed_dictionaries({"rows": st.lists(st.fixed_dictionaries({"find": TXT, "with": TXT}).filter(
        lambda r: "<" not in r["with"] and ">" not in r["with"]), max_size=3),
        "match_case": st.booleans(), "occurrence": st.sampled_from(["all", "first", "last"]),
        "anchor": st.sampled_from(["anywhere", "start", "end", "whole"])}),
    "translate": st.fixed_dictionaries({"table": st.just([{"from": "a", "to": "bb"}, {"from": "é", "to": ""}])}),
    "case": st.fixed_dictionaries({"mode": st.sampled_from(["lower", "upper", "title", "sentence", "smart"]),
                                   "roman": st.booleans()}),
    "remove": st.fixed_dictionaries({"first_n": st.integers(0, 5), "last_n": st.integers(0, 5),
                                     "digits": st.booleans(), "accents": st.booleans(),
                                     "collapse_spaces": st.booleans(), "trim": st.booleans(),
                                     "leading_dots": st.booleans(), "symbols": st.booleans()}),
    "move": st.fixed_dictionaries({"source": st.sampled_from(["first", "last"]), "n": st.integers(0, 5),
                                   "action": st.sampled_from(["move", "copy"]),
                                   "dest": st.sampled_from(["start", "end", "pos"]), "pos": SMALLINT}),
    "add": st.fixed_dictionaries({"prefix": TXT.filter(lambda s: "<" not in s and ">" not in s),
                                  "insert": st.sampled_from(["", "-", "<counter>"]), "pos": SMALLINT,
                                  "word_space": st.booleans()}),
    "numbering": st.fixed_dictionaries({"mode": st.sampled_from(["prefix", "suffix", "both", "insert"]),
                                        "start": st.integers(1, 50), "pad": st.integers(0, 4), "pos": SMALLINT,
                                        "type": st.sampled_from(["decimal", "letters", "roman"])}),
    "extension": st.fixed_dictionaries({"mode": st.sampled_from(["lower", "upper", "title", "remove"])}),
    "unicode": st.fixed_dictionaries({"form": st.sampled_from(["keep", "NFC", "NFD"])}),
    "date": st.fixed_dictionaries({"mode": st.sampled_from(["prefix", "suffix"]),
                                   "zone": st.sampled_from(["local", "utc"])}),
    "folder": st.fixed_dictionaries({"mode": st.sampled_from(["prefix", "suffix"]), "levels": st.integers(-3, 3)
                                     .filter(bool)}),
}


@st.composite
def recipes(draw, max_steps=4):
    kinds = draw(st.lists(st.sampled_from(sorted(STEP_PARAMS)), unique=True, max_size=max_steps))
    steps = tuple(Step(k, draw(st.booleans()) or True, draw(STEP_PARAMS[k])) for k in kinds)
    opts = draw(st.fixed_dictionaries({}, optional={"tar_extension": st.booleans(),
                                                    "folder_extension": st.booleans()}))
    return Recipe(steps, opts)


def _snap(ns, dirs=False):
    uniq = list(dict.fromkeys(ns))
    items = [(n, Kind.DIR if dirs and i % 3 == 0 else Kind.FILE) for i, n in enumerate(uniq)]
    return snapshot((b"/data/x", items))


@SET
@given(st.lists(names, min_size=1, max_size=6), recipes())
def test_never_raises_deterministic_and_reencodes(ns, recipe):
    snap = _snap(ns, dirs=True)
    sel = tuple(range(len(snap.entries)))
    p1 = evaluate(snap, recipe, ctx(tz="Europe/Berlin"), sel)
    p2 = evaluate(snap, recipe, ctx(tz="Europe/Berlin"), sel)
    assert p1 == p2                                       # P10, deterministic
    for r in p1.rows:
        assert os.fsencode(r.new_text) == r.new_bytes     # output re-encodes with surrogateescape
        assert r.changed == (r.new_bytes != snap.entries[r.entry_id].name)


@SET
@given(st.lists(names, min_size=1, max_size=4), recipes())
def test_disabled_steps_are_identity(ns, recipe):
    snap = _snap(ns)
    off = Recipe(tuple(Step(s.kind, False, s.params) for s in recipe.steps), recipe.options)
    pv = evaluate(snap, off, ctx(), tuple(range(len(snap.entries))))
    assert not any(r.changed for r in pv.rows)


@SET
@given(_text_names, st.integers(-30, 30))
def test_insert_never_splits_a_grapheme(name, pos):
    assume("\x01" not in name)
    snap = snapshot((b"/d", [os.fsencode(name)]))
    rec = Recipe((Step("add", True, {"insert": "\x01", "pos": pos}),), {"tar_extension": False})
    out = evaluate(snap, rec, ctx(), (0,)).rows[0].new_text
    from batch_name_edit.engine.text import split_name
    stem, _ = split_name(name, tar=False)
    left = out.split("\x01")[0]
    g = graphemes(stem)
    assert any("".join(g[:k]) == left for k in range(len(g) + 1))


@SET
@given(_text_names, st.integers(0, 10), st.integers(0, 10))
def test_remove_first_last_keeps_whole_graphemes(name, a, b):
    snap = snapshot((b"/d", [os.fsencode(name)]))
    rec = Recipe((Step("remove", True, {"first_n": a, "last_n": b}),), {"tar_extension": False})
    out = evaluate(snap, rec, ctx(), (0,)).rows[0].new_text
    from batch_name_edit.engine.text import split_name
    stem, ext = split_name(name, tar=False)
    g = graphemes(stem)
    keep = "".join(g[a:max(a, len(g) - b)])
    assert out == (keep if ext is None else keep + "." + ext)


# --- P7 preset round-trip --------------------------------------------------------------------

@SET
@given(recipes(max_steps=8))
def test_p7_preset_round_trip(recipe):
    text = presets.dumps(recipe)
    back = presets.loads(text)
    assert back == recipe
    assert presets.dumps(back) == text


# --- P9 duplicate suffix ---------------------------------------------------------------------

small = st.sampled_from([b"a", b"A", b"b", b"a_1", b"A_1", b"b_1", b"a_2", b"c"])


@SET
@given(st.lists(small, min_size=1, max_size=8, unique=True), st.data(),
       st.sampled_from([CaseRule.SENSITIVE, CaseRule.INSENSITIVE]), st.booleans())
def test_p9_dup_suffix_keys_unique_and_disjoint_from_reserved(listing, data, rule, number_all):
    snap = snapshot((b"/d", listing), case_rule=rule)
    n = len(snap.entries)
    sel = tuple(data.draw(st.permutations(range(n)))[:data.draw(st.integers(1, n))])
    targets = {snap.path_of(snap.entries[i]): data.draw(small) for i in sel}
    rec = Recipe((Step("dupsuffix", True, {"number_all": number_all}),))
    pv = evaluate(snap, rec, ctx(pairs=targets), sel)
    assert not pv.has_errors
    key = lambda b: name_key(b, rule)  # noqa: E731
    changed = [r for r in pv.rows if r.changed]
    vacated = {snap.entries[r.entry_id].name for r in changed}
    staying = {key(nm) for nm in snap.dirs[0].listing if nm not in vacated}
    final = [key(r.new_bytes) for r in changed]
    assert len(final) == len(set(final)), "two batch targets share a key"
    assert not (set(final) & staying), "a target collides with a name that stays"

"""Table-driven tests per step (PLAN §6.1)."""
import pytest

from batch_name_edit.engine.model import Kind, Step
from helpers import T0, ctx, preview, run


def one(name, *steps, **kw):
    return run([name], *steps, **kw)[0]


def codes(pv):
    return [[d.code for d in r.diagnostics] for r in pv.rows]


# --- 1 regex ---------------------------------------------------------------------------------

@pytest.mark.parametrize("name,params,expected", [
    ("a1b22c", {"pattern": r"\d+", "replacement": "#"}, "a#b#c"),
    ("a1b22c", {"pattern": r"\d+", "replacement": "#", "mode": "first"}, "a#b22c"),
    ("a1b22c", {"pattern": r"b(\d+)", "replacement": r"X\1", "mode": "whole"}, "X22"),
    ("abc", {"pattern": r"z", "replacement": "Q", "mode": "whole"}, "abc"),
    ("John Smith", {"pattern": r"(\w+) (\w+)", "replacement": "$2, $1"}, "Smith, John"),
    ("John Smith", {"pattern": r"(?P<f>\w+) (?P<l>\w+)", "replacement": "${l}_${f}"}, "Smith_John"),
    ("john smith", {"pattern": r"(\w+) (\w+)", "replacement": r"\U\1\E \u\2"}, "JOHN Smith"),
    ("JOHN SMITH", {"pattern": r"(\w+) (\w+)", "replacement": r"\u\L\1 \2"}, "John smith"),
    ("price", {"pattern": "price", "replacement": "5$ \\$ $$"}, "5$ $ $"),
    ("ABC", {"pattern": "b", "replacement": "x", "ignore_case": True}, "AxC"),
    ("ABC", {"pattern": "b", "replacement": "x"}, "ABC"),
    ("2024-01-05 trip", {"pattern": "%1-%2-%3 %4", "replacement": "%4 %3.%2.%1", "mode": "simple"},
     "trip 05.01.2024"),
    ("no match", {"pattern": "%1-%2", "replacement": "%2", "mode": "simple"}, "no match"),
    ("100%", {"pattern": "%1%%", "replacement": "%1 pct", "mode": "simple"}, "100 pct"),
])
def test_regex(name, params, expected):
    assert one(name + ".txt", ("regex", params)) == expected + ".txt"


def test_regex_include_extension_resplits():
    assert one("a.jpeg", ("regex", {"pattern": r"\.jpeg$", "replacement": ".jpg", "include_ext": True})) == "a.jpg"
    assert one("a.txt", ("regex", {"pattern": "txt", "replacement": "md"})) == "a.txt"


@pytest.mark.parametrize("params", [
    {"pattern": "(", "replacement": ""},
    {"pattern": "(a)", "replacement": r"\2"},
    {"pattern": "(a)", "replacement": "${nope}"},
    {"pattern": "a", "replacement": "\\"},
    {"pattern": "a", "replacement": r"\q"},
    {"pattern": "a", "replacement": "x", "mode": "bogus"},
    {"pattern": "%1%1", "replacement": "", "mode": "simple"},
    {"pattern": "%1", "replacement": "%2", "mode": "simple"},
    {"pattern": "a", "replacement": "b", "bogus": 1},
])
def test_regex_invalid_params_error_every_row(params):
    _, pv = preview(["a.txt", "b.txt"], ("regex", params))
    assert all("STEP_INVALID" in c for c in codes(pv))
    assert [r.changed for r in pv.rows] == [False, False]
    assert pv.has_errors


def test_regex_timeout_is_row_error():
    _, pv = preview(["a" * 40 + ".txt"], ("regex", {"pattern": "(a|aa)+c", "replacement": ""}))
    assert codes(pv) == [["REGEX_TIMEOUT"]]


# --- 2 name ----------------------------------------------------------------------------------

@pytest.mark.parametrize("name,params,expected", [
    ("abc.txt", {"mode": "keep"}, "abc.txt"),
    ("abc.txt", {"mode": "remove"}, ".txt"),
    ("abc.txt", {"mode": "fixed", "text": "new <name>"}, "new abc.txt"),
    ("abc.txt", {"mode": "reverse"}, "cba.txt"),
    ("éa.txt", {"mode": "reverse"}, "aé.txt"),
    ("👍🏽x.txt", {"mode": "reverse"}, "x👍🏽.txt"),
    ("ep7 part 12.txt", {"mode": "pad", "width": 3}, "ep007 part 12.txt"),
    ("ep1234.txt", {"mode": "pad", "width": 3}, "ep1234.txt"),
    ("ep7.txt", {"mode": "pad", "width": 3, "pad_char": "_"}, "ep__7.txt"),
    ("IMG 2024-03-07 x.jpg", {"mode": "redate", "to_format": "%d.%m.%Y"}, "IMG 07.03.2024 x.jpg"),
    ("IMG_20240307_1.jpg", {"mode": "redate", "to_format": "%Y-%m-%d"}, "IMG_2024-03-07_1.jpg"),
    ("IMG 07-03-2024.jpg", {"mode": "redate", "to_format": "%Y-%m-%d"}, "IMG 07-03-2024.jpg"),  # never guessed
    ("IMG 07-03-2024.jpg", {"mode": "redate", "from_format": "%d-%m-%Y", "to_format": "%Y-%m-%d"},
     "IMG 2024-03-07.jpg"),
    ("IMG 2024-02-30.jpg", {"mode": "redate", "to_format": "%Y"}, "IMG 2024-02-30.jpg"),
    ("Mar 07 2024.jpg", {"mode": "redate", "from_format": "%b %d %Y", "to_format": "%Y%m%d"}, "20240307.jpg"),
])
def test_name(name, params, expected):
    assert one(name, ("name", params)) == expected


def test_name_redate_no_date_is_info():
    _, pv = preview(["nodate.jpg"], ("name", {"mode": "redate", "to_format": "%Y"}))
    assert codes(pv) == [["NO_DATE_FOUND"]] and not pv.has_errors


@pytest.mark.parametrize("params", [
    {"mode": "redate"}, {"mode": "redate", "from_format": "%Q", "to_format": "%Y"},
    {"mode": "pad", "width": 3, "pad_char": "ab"}, {"mode": "fixed", "text": "<bogus>"},
])
def test_name_invalid(params):
    _, pv = preview(["a.txt"], ("name", params))
    assert pv.has_errors


# --- 3 replace -------------------------------------------------------------------------------

R = lambda *rows, **o: ("replace", {"rows": [{"find": f, "with": w} for f, w in rows], **o})  # noqa: E731


@pytest.mark.parametrize("name,step,expected", [
    ("a-b-a", R(("a", "X")), "X-b-X"),
    ("a-b-a", R(("a", "X"), occurrence="first"), "X-b-a"),
    ("a-b-a", R(("a", "X"), occurrence="last"), "a-b-X"),
    ("a-a-a", R(("a", "X"), occurrence="nth", n=2), "a-X-a"),
    ("a-a-a", R(("a", "X"), occurrence="nth", n=9), "a-a-a"),
    ("Aaa", R(("a", "x")), "Axx"),
    ("Aaa", R(("a", "x"), match_case=False), "xxx"),
    ("abab", R(("ab", "X"), anchor="start"), "Xab"),
    ("abab", R(("ab", "X"), anchor="end"), "abX"),
    ("abab", R(("ab", "X"), anchor="whole"), "abab"),
    ("ab", R(("ab", "X"), anchor="whole"), "X"),
    ("a.b(c)", R(("(c)", "[c]")), "a.b[c]"),
    ("cat", R(("c", "b"), ("b", "h")), "hat"),                 # rows chain top to bottom
    ("cat", R(("", "zzz")), "cat"),                            # empty find ignored
    ("IMG_1234 copy", R(("IMG_* copy", "photo *"), wildcards=True), "photo 1234"),
    ("x1y", R(("x?y", "<<?>"), wildcards=True), "<1>"),
    ("abc", R(("b", "<name>")), "aabcc"),
])
def test_replace(name, step, expected):
    assert one(name + ".txt", step) == expected + ".txt"


def test_replace_does_not_touch_extension():
    assert one("txt.txt", R(("txt", "md"))) == "md.txt"


def test_replace_wildcards_more_in_with_than_find_is_error():
    for find, with_ in (("a*", "***"), ("x?y", "?-?"), ("a", "<?>")):
        _, pv = preview(["a.txt"], R((find, with_), wildcards=True))
        assert pv.has_errors, (find, with_)


# --- 4 translations --------------------------------------------------------------------------

def test_translate_single_pass_and_codepoints():
    step = ("translate", {"table": [{"from": "a", "to": "b"}, {"from": "b", "to": "c"},
                                    {"from": "U+00E9", "to": "e"}, {"from": "ß", "to": "ss"}]})
    assert one("abé ß.txt", step) == "bce ss.txt"


def test_translate_does_not_split_graphemes():
    step = ("translate", {"table": [{"from": "e", "to": "E"}]})
    assert one("ée.txt", step) == "éE.txt"
    step = ("translate", {"table": [{"from": "U+0065 U+0301", "to": "é"}]})
    assert one("é.txt", step) == "é.txt"


@pytest.mark.parametrize("table", [
    [{"from": "ab", "to": ""}], [{"from": "a", "to": "x"}, {"from": "a", "to": "y"}],
    [{"from": "U+D800", "to": ""}], [{"from": "U+110000", "to": ""}], [{"x": 1}],
])
def test_translate_invalid(table):
    _, pv = preview(["a.txt"], ("translate", {"table": table}))
    assert pv.has_errors


# --- 5 case ----------------------------------------------------------------------------------

@pytest.mark.parametrize("name,params,expected", [
    ("Hello World", {"mode": "lower"}, "hello world"),
    ("straße", {"mode": "upper"}, "STRASSE"),
    ("the lord of the rings", {"mode": "title"}, "The Lord Of The Rings"),
    ("the lord of the rings", {"mode": "smart"}, "The Lord of the Rings"),
    ("of mice and men of", {"mode": "smart"}, "Of Mice and Men Of"),
    ("a tale. of two cities", {"mode": "sentence"}, "A tale. Of two cities"),
    ("my usb stick", {"mode": "title", "exceptions": ["USB"]}, "My USB Stick"),
    ("usbstick", {"mode": "title", "exceptions": ["USB"]}, "Usbstick"),
    ("rocky iv and vi", {"mode": "title", "roman": True}, "Rocky IV And VI"),
    ("mix vix", {"mode": "title", "roman": True}, "Mix Vix"),
    ("ABC", {"mode": "same"}, "ABC"),
    ("i\u0307stanbul city", {"mode": "smart"}, "I\u0307stanbul City"),   # full mapping, no folding tricks
])
def test_case(name, params, expected):
    assert one(name + ".TXT", ("case", params)) == expected + ".TXT"


# --- 6 remove --------------------------------------------------------------------------------

@pytest.mark.parametrize("name,params,expected", [
    ("abcdef", {"first_n": 2}, "cdef"),
    ("abcdef", {"last_n": 2}, "abcd"),
    ("abcdef", {"first_n": 1, "last_n": 1, "range_from": 3, "range_to": 4}, "be"),   # all from the entering stem
    ("abcdef", {"first_n": 10}, ""),
    ("abcdef", {"range_from": -2, "range_to": -1}, "abcd"),
    ("a1b2-c_3", {"chars": "0-9_"}, "ab-c"),
    ("a-b-c", {"chars": "-"}, "abc"),
    ("The Best of The Best", {"words": "the of"}, " Best   Best"),
    ("The Best of The Best", {"words": "the of", "collapse_spaces": True, "trim": True}, "Best Best"),
    ("artist - title", {"crop": "before", "crop_text": " - "}, " - title"),
    ("artist - title", {"crop": "before", "crop_text": " - ", "crop_remove_delim": True}, "title"),
    ("a-b-c", {"crop": "after", "crop_text": "-"}, "a-"),
    ("a-b-c", {"crop": "after", "crop_text": "-", "crop_last": True, "crop_remove_delim": True}, "a-b"),
    ("x [1] y [2] z", {"crop": "between", "crop_text": "[", "crop_text2": "]"}, "x  y  z"),
    ("x [1 y", {"crop": "between", "crop_text": "[", "crop_text2": "]"}, "x [1 y"),
    ("a1٣b", {"digits": True}, "ab"),
    ("a1b!", {"letters": True}, "1!"),
    ("a.b,c!€", {"symbols": True}, "abc"),
    ("añb😀", {"non_ascii": True}, "ab"),
    ("Café Ångström", {"accents": True}, "Cafe Angstrom"),
    ("...hidden", {"leading_dots": True}, "hidden"),
    ("  a \t b  ", {"collapse_spaces": True}, " a b "),
    ("  a  ", {"trim": True}, "a"),
])
def test_remove(name, params, expected):
    assert one(name + ".txt", ("remove", params)) == expected + ".txt"


def test_removed_tag_collects_positional_and_crop_text():
    out = one("abcdef-zz.txt", ("remove", {"first_n": 1, "crop": "after", "crop_text": "-"}),
              ("add", {"suffix": "[<removed>]"}))
    assert out == "bcdef-[azz].txt"


# --- 7 move/copy -----------------------------------------------------------------------------

@pytest.mark.parametrize("name,params,expected", [
    ("2024 trip", {"source": "first", "n": 4, "dest": "end", "separator": " "}, " trip 2024"),
    ("2024 trip", {"source": "first", "n": 5, "dest": "end"}, "trip2024 "),
    ("trip 2024", {"source": "last", "n": 4, "dest": "start", "separator": "_"}, "2024_trip "),
    ("abc", {"source": "first", "n": 1, "action": "copy", "dest": "end"}, "abca"),
    ("abcdef", {"source": "range", "range_from": 2, "range_to": 3, "dest": "pos", "pos": 2}, "adbcef"),
    ("abc", {"source": "first", "n": 0}, "abc"),
    ("abc", {"source": "first", "n": 3, "dest": "end", "separator": "-"}, "abc"),
])
def test_move(name, params, expected):
    assert one(name + ".txt", ("move", params)) == expected + ".txt"


# --- 8 add -----------------------------------------------------------------------------------

@pytest.mark.parametrize("name,params,expected", [
    ("b", {"prefix": "a_", "suffix": "_c"}, "a_b_c"),
    ("abcd", {"insert": "-", "pos": 2}, "ab-cd"),
    ("abcd", {"insert": "-", "pos": -1}, "abc-d"),
    ("abcd", {"insert": "-", "pos": 99}, "abcd-"),
    ("myFile2Name", {"word_space": True}, "my File2 Name"),
    ("x", {"prefix": "<<"}, "<x"),
    ("x", {"suffix": " (<counter>)"}, "x (1)"),
])
def test_add(name, params, expected):
    assert one(name + ".txt", ("add", params)) == expected + ".txt"


# --- 9 date ----------------------------------------------------------------------------------

def test_date_modified_prefix_utc_and_local():
    assert one("a.jpg", ("date", {"mode": "prefix", "zone": "utc"})) == "2023-11-14_a.jpg"
    assert one("a.jpg", ("date", {"mode": "suffix", "format": "time", "separator": " "}),
               context=ctx(tz="Asia/Tokyo")) == "a 07-13-20.jpg"


def test_date_dst_resolved_per_timestamp():
    summer = 1_688_000_000 * 10**9  # 2023-06-29, CEST (+2)
    names = [("w.jpg", Kind.FILE, {}), ("s.jpg", Kind.FILE, {"mtime_ns": summer})]
    out = run(names, ("date", {"mode": "prefix", "format": "custom", "custom_format": "%H%z"}),
              context=ctx(tz="Europe/Berlin"))
    assert out == ["23+0100_w.jpg", "02+0200_s.jpg"]


def test_date_missing_birth_time_adds_nothing():
    _, pv = preview(["a.jpg"], ("date", {"mode": "prefix", "source": "created"}))
    assert pv.rows[0].new_text == "a.jpg" and codes(pv) == [["NO_DATE"]]


def test_date_before_1970_and_offset():
    names = [("old.jpg", Kind.FILE, {"mtime_ns": -86400 * 10**9})]
    assert run(names, ("date", {"mode": "prefix", "zone": "utc"})) == ["1969-12-31_old.jpg"]
    assert run(names, ("date", {"mode": "prefix", "zone": "utc", "offset_hours": 24})) == ["1970-01-01_old.jpg"]


def test_date_now_and_accessed():
    assert one("a.jpg", ("date", {"mode": "suffix", "source": "now", "format": "ymd_compact"})) == "a_20231114.jpg"
    assert one("a.jpg", ("date", {"mode": "suffix", "source": "accessed", "format": "custom",
                                  "custom_format": "%S"})) == "a_21.jpg"


# --- 10 folder -------------------------------------------------------------------------------

@pytest.mark.parametrize("params,expected", [
    ({"mode": "prefix"}, "photos_a.jpg"),
    ({"mode": "suffix", "levels": 2, "separator": "-"}, "a-data-photos.jpg"),
    ({"mode": "prefix", "levels": 9}, "data_photos_a.jpg"),
    ({"mode": "prefix", "levels": -2}, "data_a.jpg"),
    ({"mode": "prefix", "levels": -5}, "a.jpg"),
])
def test_folder(params, expected):
    assert one("a.jpg", ("folder", params)) == expected


def test_folder_row_uses_parents_not_itself():
    assert run([("sub", Kind.DIR)], ("folder", {"mode": "prefix"})) == ["photos_sub"]


# --- 11 numbering ----------------------------------------------------------------------------

@pytest.mark.parametrize("params,expected", [
    ({"mode": "prefix"}, ["1_a.txt", "2_b.txt", "3_c.txt"]),
    ({"mode": "suffix", "start": 9, "pad": 3, "separator": "-"}, ["a-009.txt", "b-010.txt", "c-011.txt"]),
    ({"mode": "suffix", "start": 1, "step": -1, "pad": 3}, ["a_001.txt", "b_000.txt", "c_-001.txt"]),
    ({"mode": "both", "separator": ""}, ["1a1.txt", "2b2.txt", "3c3.txt"]),
    ({"mode": "insert", "pos": 1}, ["a1.txt", "b2.txt", "c3.txt"]),
    ({"mode": "prefix", "type": "letters", "start": 26}, ["z_a.txt", "aa_b.txt", "ab_c.txt"]),
    ({"mode": "prefix", "type": "roman", "start": 3}, ["III_a.txt", "IV_b.txt", "V_c.txt"]),
    ({"mode": "prefix", "type": "base", "base": 16, "start": 15, "case": "upper"}, ["F_a.txt", "10_b.txt", "11_c.txt"]),
])
def test_numbering(params, expected):
    assert run(["a.txt", "b.txt", "c.txt"], ("numbering", params)) == expected


def test_numbering_follows_visible_order_and_unchanged_rows_consume():
    out = run(["a.txt", "b.txt", "c.txt"], ("numbering", {"mode": "prefix"}), select=[2, 0, 1])
    assert out == ["1_c.txt", "2_a.txt", "3_b.txt"]


def test_numbering_out_of_range_is_row_error_but_consumes():
    _, pv = preview(["a", "b", "c"], ("numbering", {"mode": "prefix", "type": "letters", "start": 0}))
    assert codes(pv)[0] == ["NUMBER_OUT_OF_RANGE"]
    assert [r.new_text for r in pv.rows[1:]] == ["a_b", "b_c"]


def test_numbering_restart_per_folder_and_prefix():
    from batch_name_edit.engine.model import Recipe
    from batch_name_edit.engine.pipeline import evaluate
    from helpers import snapshot
    snap = snapshot((b"/x/s1", ["k", "m"]), (b"/x/s2", ["q"]))
    rec = Recipe((Step("numbering", True, {"mode": "suffix", "restart_per_folder": True}),))
    assert [r.new_text for r in evaluate(snap, rec, ctx(), (0, 1, 2)).rows] == ["k_1", "m_2", "q_1"]
    out = run(["ab1", "ab2", "cd1"], ("numbering", {"mode": "suffix", "restart_on_prefix": 2}))
    assert out == ["ab1_1", "ab2_2", "cd1_1"]


def test_numbering_continues_after_an_earlier_row_error():
    _, pv = preview(["a" * 40, "b"], ("regex", {"pattern": "(a|aa)+c", "replacement": ""}),
                    ("numbering", {"mode": "suffix"}))
    assert codes(pv)[0] == ["REGEX_TIMEOUT"] and pv.rows[1].new_text == "b_2"


# --- 12 extension / 14 unicode ---------------------------------------------------------------

@pytest.mark.parametrize("name,params,expected", [
    ("a.JPG", {"mode": "lower"}, "a.jpg"),
    ("a.jpg", {"mode": "upper"}, "a.JPG"),
    ("a.tar.gz", {"mode": "title"}, "a.Tar.Gz"),
    ("a.jpeg", {"mode": "fixed", "text": ".jpg"}, "a.jpg"),
    ("noext", {"mode": "fixed", "text": "txt"}, "noext.txt"),
    ("a.jpg", {"mode": "add", "text": "bak"}, "a.jpg.bak"),
    ("a.tar.gz", {"mode": "remove"}, "a"),
    ("noext", {"mode": "lower"}, "noext"),
])
def test_extension(name, params, expected):
    assert one(name, ("extension", params)) == expected


def test_extension_skips_folders_unless_option():
    assert run([("dir.d", Kind.DIR)], ("extension", {"mode": "upper"})) == ["dir.d"]
    assert run([("dir.d", Kind.DIR)], ("extension", {"mode": "upper"}),
               options={"folder_extension": True}) == ["dir.D"]


def test_extension_fixed_empty_is_error():
    _, pv = preview(["a.txt"], ("extension", {"mode": "fixed", "text": "."}))
    assert pv.has_errors


def test_unicode_form():
    nfd = "café.txt"
    assert one(nfd, ("unicode", {"form": "NFC"})) == "café.txt"
    assert one("café.txt", ("unicode", {"form": "NFD"})) == nfd
    assert one(nfd, ("case", {"mode": "upper"})) == "CAFÉ.txt"   # no implicit normalisation


# --- recipe-level ----------------------------------------------------------------------------

def test_disabled_step_is_identity_and_order_is_fixed():
    assert one("a.txt", Step("add", False, {"prefix": "x"})) == "a.txt"
    # case runs (step 5) before add (step 8) regardless of list order
    assert one("a.txt", ("add", {"prefix": "x"}), ("case", {"mode": "upper"})) == "xA.txt"


def test_unknown_step_option_and_duplicate_step_are_errors():
    for steps, opts in (((("nope", {}),), None), ((("case", {}), ("case", {})), None), ((), {"zzz": True})):
        _, pv = preview(["a.txt"], *steps, options=opts)
        assert pv.has_errors


def test_non_utf8_name_round_trips_and_gets_ack():
    raw = b"bad\xff.txt"
    snap, pv = preview([raw], ("case", {"mode": "upper"}))
    r = pv.rows[0]
    assert r.new_bytes == b"BAD\xff.TXT"[:3] + b"\xff.txt" and "NON_UTF8_NAME" in [d.code for d in r.diagnostics]
    _, pv = preview([raw], ("add", {"prefix": "x"}))
    assert pv.rows[0].new_bytes == b"xbad\xff.txt"


def test_changed_compares_bytes():
    _, pv = preview(["A.txt"], ("case", {"mode": "lower"}))
    assert pv.rows[0].changed and pv.rows[0].new_bytes == b"a.txt"
    _, pv = preview(["a.txt"], ("case", {"mode": "lower"}))
    assert not pv.rows[0].changed

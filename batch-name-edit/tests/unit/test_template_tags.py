import pytest
import regex

from batch_name_edit.engine import tags
from batch_name_edit.engine.transforms import template as T
from helpers import ctx, preview, run


# --- replacement templates -------------------------------------------------------------------

def test_parse_every_token_kind():
    toks = T.parse(r"a\1$2${3}${nm}\U\L\E\u\l\\\$$$ $x")
    assert toks == (T.Lit("a"), T.Ref(1), T.Ref(2), T.Ref(3), T.Ref("nm"), T.CaseOp("U"), T.CaseOp("L"),
                    T.CaseOp("E"), T.CaseOp("u"), T.CaseOp("l"), T.Lit("\\$$ $x"))


@pytest.mark.parametrize("bad", ["\\", r"\0", r"\n", "${", "${}", "${a-b}"])
def test_parse_errors(bad):
    with pytest.raises(T.TemplateError):
        T.parse(bad)


def test_check_refs():
    rx = regex.compile(r"(a)(?P<b>b)")
    T.check_refs(T.parse(r"\1\2${b}"), rx.groups, dict(rx.groupindex))
    for bad in (r"\3", "${c}", "${0}"):
        with pytest.raises(T.TemplateError):
            T.check_refs(T.parse(bad), rx.groups, dict(rx.groupindex))


@pytest.mark.parametrize("tpl,expected", [
    (r"\U\1 \2", "HELLO WORLD"),
    (r"\U\1\E \2", "HELLO world"),
    (r"\u\1 \u\2", "Hello World"),
    (r"\U\l\1", "hELLO"),          # one-shot after a mode switch
    (r"\L\u\1\2", "Helloworld"),
    (r"\u\3\1", "Hello"),           # empty group keeps the one-shot pending
    (r"x\U", "x"),
])
def test_expand_case_nesting(tpl, expected):
    m = regex.match(r"(hello) (world)()", "hello world")
    assert T.expand(T.parse(tpl), m) == expected


def test_expand_unmatched_group_is_empty():
    m = regex.match(r"(a)|(b)", "b")
    assert T.expand(T.parse(r"[\1][\2]"), m) == "[][b]"


# --- tags ------------------------------------------------------------------------------------

@pytest.mark.parametrize("field", ["<nope>", "<name:x>", "<rand>", "<rand:0>", "<rand:65>", "<name|bogus>",
                                   "<name|pad>", "<name|pad:3:ab>", "<name|sub:x>", "<name", "<na<me>",
                                   "<mtime:>", "<name|replace:a>"])
def test_tag_compile_errors(field):
    with pytest.raises(tags.TagError):
        tags.compile_field(field)


def test_literal_angle_and_plain():
    f = tags.compile_field("a<<b>c")
    assert f.is_plain and f.parts == ("a<b>c",)


@pytest.mark.parametrize("field,expected", [
    ("<name>", "Photo"), ("<origname>", "Photo"), ("<ext>", "JPG"), ("<counter>", "1"),
    ("<folder>", "photos"), ("<size>", "10"), ("<count>", "1"),
    ("<mtime>", "2023-11-14"), ("<mtime:%Y%m%d-%H>", "20231114-22"), ("<now:%Y>", "2023"),
    ("<name|upper>", "PHOTO"), ("<name|lower>", "photo"), ("<name|sub:2:3>", "hot"),
    ("<name|sub:-2>", "to"), ("<counter|pad:4>", "0001"), ("<counter|pad:3:_>", "__1"),
    ("<name|replace:o:0>", "Ph0t0"), ("<removed|default:none>", "none"), ("<name|lower|title>", "Photo"),
    ("< name >", "Photo"),
])
def test_tag_values(field, expected):
    assert run(["Photo.JPG"], ("add", {"prefix": field + "|"})) == [expected + "|Photo.JPG"]


def test_clip_tag_needs_captured_clipboard():
    _, pv = preview(["a.txt"], ("add", {"prefix": "<clip>"}))
    assert [d.code for d in pv.rows[0].diagnostics] == ["NO_CLIPBOARD"]
    assert run(["a.txt"], ("add", {"prefix": "<clip>_"}), context=ctx(clipboard="Hi")) == ["Hi_a.txt"]


def test_random_tags_deterministic_per_seed_and_entry():
    step = ("add", {"suffix": "_<rand:8>_<randnum:4>_<randchar:3>_<uuid>"})
    a = run(["a.txt", "b.txt"], step)
    assert a == run(["a.txt", "b.txt"], step)
    assert a[0] != a[1]
    b = run(["a.txt", "b.txt"], step, context=ctx(rng_seed=b"\x01" * 32))
    assert a != b
    parts = a[0][:-4].split("_")
    assert len(parts[1]) == 8 and parts[2].isdigit() and parts[3].isalpha()
    assert regex.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", parts[4])


def test_random_stable_across_unrelated_edits():
    a = run(["a.txt"], ("add", {"suffix": "_<rand:6>"}))
    b = run(["a.txt"], ("add", {"suffix": "_<rand:6>"}), ("case", {"mode": "upper"}))
    assert a[0][0] == "a" and b[0][0] == "A" and a[0][1:] == b[0][1:]


def test_count_tag_marks_preview():
    _, pv = preview(["a.txt"], ("add", {"suffix": "<count>"}))
    assert pv.uses_dir_count
    _, pv = preview(["a.txt"], ("add", {"suffix": "x"}))
    assert not pv.uses_dir_count

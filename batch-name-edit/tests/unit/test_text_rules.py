import pytest

from batch_name_edit.engine.text import sentence_case, split_name, title_case


@pytest.mark.parametrize("name,expected", [
    (".bashrc", (".bashrc", None)),
    ("noext", ("noext", None)),
    ("a.tar.gz", ("a", "tar.gz")),
    (".tar.gz", (".tar", "gz")),
    ("..tar.gz", ("..tar", "gz")),
    ("a.", ("a.", None)),
    ("Mr. Smith notes", ("Mr. Smith notes", None)),
    ("photo.JPG", ("photo", "JPG")),
    ("a.b.c", ("a.b", "c")),
    ("x.verylongextension_over20", ("x.verylongextension_over20", None)),
    ("x." + "e" * 20, ("x", "e" * 20)),
    ("x.A.TAR.GZ", ("x.A", "TAR.GZ")),
    ("x.tar", ("x", "tar")),
    ("é.ｊｐｇ", ("é", "ｊｐｇ")),
])
def test_extension_rule(name, expected):
    assert split_name(name) == expected


def test_extension_rule_options():
    assert split_name("a.tar.gz", tar=False) == ("a.tar", "gz")
    assert split_name("folder.d", is_dir=True) == ("folder.d", None)
    assert split_name("folder.d", is_dir=True, folder_ext=True) == ("folder", "d")


@pytest.mark.parametrize("s,expected", [
    ("don't stop", "Don't Stop"),
    ("3rd place", "3rd Place"),
    ("hello-world_foo", "Hello-World_Foo"),
    ("école normale", "École Normale"),   # combining mark does not start a new word
    ("ÉCOLE", "École"),
    ("o’neil", "O’neil"),
])
def test_title_case(s, expected):
    assert title_case(s) == expected


def test_sentence_case():
    assert sentence_case("HELLO. how ARE you? fine!great") == "Hello. How are you? Fine!great"

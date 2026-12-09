import os

import pytest

from batch_name_edit.engine.protected import ProtectedPaths, xdg_user_dirs

HOME = b"/home/tester"


@pytest.fixture
def pp(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "user-dirs.dirs").write_bytes(
        b'# comment\nXDG_DOCUMENTS_DIR="$HOME/Documents"\nXDG_DESKTOP_DIR="$HOME/"\n'
        b'XDG_PICTURES_DIR="/data/Pics"\n')
    monkeypatch.setenv("XDG_CONFIG_HOME", str(cfg))
    app = (b"/home/tester/.local/state/batch-name-edit", b"/data/bne-config")
    return ProtectedPaths(home=HOME, user=b"tester", extra=(b"/data/keep",), app=app)


def codes(pp, path, is_dir=None):
    return {p.code for p in pp.check(path, is_dir=is_dir)}


@pytest.mark.parametrize("path,expected", [
    (b"/", {"PROTECTED_SYSTEM"}),
    (b"/usr", {"PROTECTED_SYSTEM"}),
    (b"/etc/fstab", {"PROTECTED_SYSTEM"}),
    (b"/usrlocal/x", set()),                    # prefix match is per path component
    (b"/run/user/1000/x", {"PROTECTED_SYSTEM"}),
    (b"/run/media/tester/USB/photo.jpg", set()),
    (b"/run/media/tester/USB", {"PROTECTED_SYSTEM"}),   # the mount point itself
    (b"/run/media/other/USB/photo.jpg", {"PROTECTED_SYSTEM"}),
    (b"/run/media/tester", {"PROTECTED_SYSTEM", "PROTECTED_TOPLEVEL"}),
    (b"/home", {"PROTECTED_TOPLEVEL", "PROTECTED_APP_STATE_PARENT"}),
    (HOME, {"PROTECTED_TOPLEVEL", "PROTECTED_APP_STATE_PARENT"}),
    (HOME + b"/", {"PROTECTED_TOPLEVEL", "PROTECTED_APP_STATE_PARENT"}),
    (b"/mnt", {"PROTECTED_TOPLEVEL"}),
    (b"/mnt/disk/a.txt", set()),
    (b"/media", {"PROTECTED_TOPLEVEL"}),
    (HOME + b"/photos/a.jpg", set()),
    (HOME + b"/.config", {"PROTECTED_HOME_DOTDIR"}),
    (HOME + b"/.config/x.conf", {"PROTECTED_HOME_DOTDIR"}),
    (HOME + b"/photos/.hidden", set()),
    (HOME + b"/code/repo/.git", {"PROTECTED_VCS"}),
    (HOME + b"/code/repo/.git/HEAD", {"PROTECTED_VCS"}),
    (HOME + b"/code/repo/.gitignore", set()),
    (HOME + b"/code/.hg/store", {"PROTECTED_VCS"}),
    (HOME + b"/Documents", {"XDG_USER_DIR"}),
    (HOME + b"/Documents/a.txt", set()),
    (b"/data/Pics", {"XDG_USER_DIR"}),
    (b"/data/keep", {"PROTECTED_USER_LIST"}),
    (b"/data/keep/a", {"PROTECTED_USER_LIST"}),
    (b"/data/keeper", set()),
    (b"/data/bne-config/presets/x.json", {"PROTECTED_APP_STATE"}),
    (HOME + b"/.local/state/batch-name-edit", {"PROTECTED_APP_STATE"}),
    (HOME + b"/.local/state", {"PROTECTED_HOME_DOTDIR", "PROTECTED_APP_STATE_PARENT"}),   # parents of the app's state
    (b"/data", {"PROTECTED_APP_STATE_PARENT"}),
    (b"/data/bne-config-old", set()),                              # per path component
])
def test_table(pp, path, expected):
    assert codes(pp, path, is_dir=True) == expected


def test_home_dotfile_vs_dotdir(pp):
    assert codes(pp, HOME + b"/.bashrc", is_dir=False) == {"HOME_DOTFILE"}
    assert codes(pp, HOME + b"/.bashrc", is_dir=True) == {"PROTECTED_HOME_DOTDIR"}
    [p] = pp.check(HOME + b"/.bashrc", is_dir=False)
    assert p.severity == "ACK"


def test_app_state_is_never_overridable_and_short_circuits(pp):
    out = pp.check(b"/data/bne-config/.git")
    assert [(p.code, p.overridable) for p in out] == [("PROTECTED_APP_STATE", False)]


def test_severity_and_overridable(pp):
    for p in pp.check(b"/etc/x"):
        assert p.severity == "ERROR" and p.overridable
    for p in pp.check(HOME + b"/Documents"):
        assert p.severity == "ACK"


def test_dotdir_detection_from_disk(tmp_path):
    home = os.fsencode(str(tmp_path))
    (tmp_path / ".dir").mkdir()
    (tmp_path / ".file").write_bytes(b"")
    p = ProtectedPaths(home=home, user=b"u", app=())
    assert {x.code for x in p.check(home + b"/.dir")} == {"PROTECTED_HOME_DOTDIR"}
    assert {x.code for x in p.check(home + b"/.file")} == {"HOME_DOTFILE"}


def test_user_dirs_missing_file_is_fine(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "none"))
    assert xdg_user_dirs(HOME) == ()


def test_default_app_dirs_follow_xdg(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "st"))
    p = ProtectedPaths(home=HOME, user=b"u")
    target = os.fsencode(str(tmp_path / "st" / "batch-name-edit" / "journal" / "x"))
    assert [x.code for x in p.check(target)] == ["PROTECTED_APP_STATE"]


def test_parent_of_app_state_is_never_overridable(pp):
    # a custom, non-hidden XDG_STATE_HOME: renaming its parent would move the live journals
    out = pp.check(b"/data", is_dir=True)
    assert [(p.code, p.overridable) for p in out] == [("PROTECTED_APP_STATE_PARENT", False)]


# --- the fast path in validate gives exactly the full check's answer -----------------------------

from hypothesis import HealthCheck, given, settings, strategies as st  # noqa: E402

from batch_name_edit.engine import protected as _P  # noqa: E402


def _segments(pp):
    segs = {b"a", b"x y", b".hidden", b".git", b".svn", b"media", b"run", b"tester", b"..", b".", b"",
            b"batch-name-edit", b"Documents", b"Pics", b"keep", b"disk", b"\xff"}
    for p in (*pp.app, *_P.SYSTEM_TOP, *pp.user_dirs, *pp.extra, pp.home, b"/run/media/tester"):
        segs.update(s for s in p.split(b"/") if s)
    return sorted(segs)


@settings(max_examples=3000, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.data())
def test_check_in_dir_equals_check(pp, data):
    if data.draw(st.booleans()):
        # app folders outside home (custom XDG paths) and no user-dirs file: then nothing makes
        # the home folder itself special, and only check_in_dir's own home rule protects it
        old = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = "/nonexistent-bne-config"
        try:
            pp = ProtectedPaths(home=HOME, user=b"tester", extra=(b"/data/keep",), app=(b"/srv2/bne-state",))
        finally:
            os.environ["XDG_CONFIG_HOME"] = old
        assert pp.user_dirs == ()
    segs = _segments(pp)
    seg = st.sampled_from(segs)
    folder = b"/" + b"/".join(data.draw(st.lists(seg, min_size=0, max_size=6)))
    if data.draw(st.booleans()):           # also exactly the protected paths and their parents
        base = data.draw(st.sampled_from([*pp.app, *_P.SYSTEM_TOP, *pp.user_dirs, *pp.extra, pp.home,
                                          b"/run/media/tester", b"/home", b"/run", b"/"]))
        folder = data.draw(st.sampled_from([base, os.path.dirname(base)]))
    name = data.draw(st.one_of(seg, st.binary(max_size=4)))
    is_dir = data.draw(st.booleans())
    full = pp.check(os.path.join(folder, name), is_dir=is_dir)
    assert pp.check_in_dir(folder, name, is_dir) == full, (folder, name, is_dir)


def test_check_in_dir_takes_the_full_check_for_the_home_folder_and_vcs(pp):
    assert {p.code for p in pp.check_in_dir(HOME, b".bashrc", False)} == {"HOME_DOTFILE"}
    assert {p.code for p in pp.check_in_dir(b"/data/x", b".git", True)} == {"PROTECTED_VCS"}
    assert pp.check_in_dir(b"/data/x", b"photo.jpg", False) == []

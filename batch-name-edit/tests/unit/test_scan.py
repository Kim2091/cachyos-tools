import os

import pytest

from batch_name_edit.engine import scan
from batch_name_edit.engine.fsinfo import FsInfo, broad_key, detect_case_rule, key_rule_for, name_key
from batch_name_edit.engine.model import CaseRule, Kind, NameRules
from batch_name_edit.engine import sysops

pytestmark = pytest.mark.realfs


def touch(p, data=b""):
    with open(p, "wb") as f:
        f.write(data)


def B(p):
    return os.fsencode(str(p))


def test_items_symlink_is_listed_as_link_not_target(realdir):
    (realdir / "elsewhere").mkdir()
    touch(realdir / "elsewhere" / "target.txt", b"x")
    os.symlink("elsewhere/target.txt", realdir / "link.txt")
    snap = scan.scan_items([B(realdir / "link.txt")])
    assert len(snap.entries) == 1
    e = snap.entries[0]
    assert e.name == b"link.txt" and e.kind is Kind.SYMLINK
    assert e.link_target == b"elsewhere/target.txt"
    assert snap.dirs[e.dir_id].path == os.path.realpath(B(realdir))


def test_items_trailing_slash_on_symlinked_dir_still_means_the_link(realdir):
    (realdir / "real").mkdir()
    os.symlink("real", realdir / "alias")
    snap = scan.scan_items([B(realdir / "alias") + b"/"])
    assert snap.entries[0].name == b"alias" and snap.entries[0].kind is Kind.SYMLINK


def test_items_parent_symlink_is_canonicalised(realdir):
    (realdir / "real").mkdir()
    touch(realdir / "real" / "f")
    os.symlink("real", realdir / "alias")
    snap = scan.scan_items([B(realdir / "alias" / "f"), B(realdir / "real" / "f")])
    assert len(snap.entries) == 1, "same entry through two paths must be de-duplicated"
    assert snap.dirs[0].path == os.path.realpath(B(realdir / "real"))


@pytest.mark.parametrize("arg", [b"/", b"", b"x/.", b"x/.."])
def test_items_rejects_root_dot_dotdot(realdir, arg):
    with pytest.raises(scan.ScanError):
        scan.scan_items([arg], cwd=B(realdir))


def test_items_missing(realdir):
    with pytest.raises(scan.ScanError):
        scan.scan_items([B(realdir / "nope")])


def test_folder_scan_filters_and_hidden(realdir):
    touch(realdir / "a.jpg"); touch(realdir / "b.JPG"); touch(realdir / "c.txt"); touch(realdir / ".hidden.jpg")
    (realdir / "sub").mkdir()
    snap = scan.scan_folder(B(realdir), scan.ScanOptions(masks=("*.jpg",)))
    assert sorted(e.name for e in snap.entries) == [b"a.jpg", b"b.JPG"]
    snap = scan.scan_folder(B(realdir), scan.ScanOptions(include_dirs=False))
    assert b"sub" not in [e.name for e in snap.entries]
    snap = scan.scan_folder(B(realdir), scan.ScanOptions(include_hidden=True))
    assert b".hidden.jpg" in [e.name for e in snap.entries]
    # listing contains every name, including filtered-out ones (for collision checks)
    assert set(snap.dirs[0].listing) == {b"a.jpg", b"b.JPG", b"c.txt", b".hidden.jpg", b"sub"}


def test_recursion_never_follows_symlinks_and_guards_loops(realdir):
    (realdir / "d1" / "d2").mkdir(parents=True)
    touch(realdir / "d1" / "d2" / "deep.txt")
    os.symlink("..", realdir / "d1" / "d2" / "up")  # loop via symlink
    os.symlink(str(realdir / "d1"), realdir / "dlink")
    snap = scan.scan_folder(B(realdir), scan.ScanOptions(recursive=True))
    names = sorted((e.rel_dir, e.name, e.kind) for e in snap.entries)
    assert (b"d1/d2", b"deep.txt", Kind.FILE) in names
    assert (b"", b"dlink", Kind.SYMLINK) in names
    assert (b"d1/d2", b"up", Kind.SYMLINK) in names
    assert not any(r.startswith(b"dlink") for r, _, _ in names)
    assert len(snap.dirs) == 3


def test_depth_limit(realdir):
    p = realdir
    for i in range(5):
        p = p / f"l{i}"
    p.mkdir(parents=True)
    snap = scan.scan_folder(B(realdir), scan.ScanOptions(recursive=True, max_depth=2))
    assert max(e.depth for e in snap.entries) == 2
    assert any("depth limit" in n for n in snap.notices)


def test_item_limit(realdir):
    for i in range(30):
        touch(realdir / f"f{i:02}")
    snap = scan.scan_folder(B(realdir), scan.ScanOptions(max_items=10))
    assert len(snap.entries) == 10 and any("limit" in n for n in snap.notices)


def test_cancel(realdir):
    touch(realdir / "a")
    with pytest.raises(scan.ScanCancelled):
        scan.scan_folder(B(realdir), scan.ScanOptions(cancel=lambda: True))


def test_non_utf8_names_round_trip(realdir):
    raw = b"bad-\xff\xfe-name"
    fd = sysops.open_dir(B(realdir))
    os.close(os.open(raw, os.O_CREAT | os.O_WRONLY, dir_fd=fd))
    os.mkdir(b"dir-\xe9", dir_fd=fd)
    os.close(fd)
    snap = scan.scan_folder(B(realdir), scan.ScanOptions(recursive=True))
    names = {e.name for e in snap.entries}
    assert raw in names and b"dir-\xe9" in names
    e = next(e for e in snap.entries if e.name == raw)
    assert os.fsencode(e.text) == raw


def test_hard_links_and_identity_fields(realdir):
    touch(realdir / "one", b"12345")
    os.link(realdir / "one", realdir / "two")
    snap = scan.scan_folder(B(realdir))
    by = {e.name: e for e in snap.entries}
    assert by[b"one"].ino == by[b"two"].ino and by[b"one"].nlink == 2
    assert by[b"one"].size == 5 and by[b"one"].mtime_ns == os.lstat(realdir / "one").st_mtime_ns


def test_volume_is_allowlisted_here(realdir):
    snap = scan.scan_folder(B(realdir))
    vol = snap.dirs[0].volume
    assert vol.fstype in ("tmpfs", "btrfs")
    assert vol.allowlisted and vol.refusal is None
    if vol.fstype == "btrfs":
        assert vol.uuid is not None


# --- case rule procedure -------------------------------------------------------------------


def test_case_rule_sensitive_dir(realdir):
    touch(realdir / "Photo.JPG")
    fd = sysops.open_dir(B(realdir))
    try:
        assert detect_case_rule(fd, dict(sysops.list_dir(fd)), CaseRule.UNKNOWN) is CaseRule.SENSITIVE
    finally:
        os.close(fd)


def test_case_rule_hard_link_pair_is_not_mistaken_for_insensitive(realdir):
    # foo.txt and FOO.TXT are two names for ONE inode on a case-sensitive fs (review finding 7).
    touch(realdir / "foo.txt")
    os.link(realdir / "foo.txt", realdir / "FOO.TXT")
    fd = sysops.open_dir(B(realdir))
    try:
        assert detect_case_rule(fd, dict(sysops.list_dir(fd)), CaseRule.INSENSITIVE) is CaseRule.SENSITIVE
    finally:
        os.close(fd)


def test_case_rule_hard_link_pair_alone_via_probe(realdir):
    # Only the pair plus nothing else cased: step 1 catches it; also check the probe skips
    # candidates whose swapped name is listed.
    touch(realdir / "x"); os.link(realdir / "x", realdir / "X")
    touch(realdir / "Other")
    fd = sysops.open_dir(B(realdir))
    try:
        listing = dict(sysops.list_dir(fd))
        assert detect_case_rule(fd, listing, CaseRule.UNKNOWN) is CaseRule.SENSITIVE
    finally:
        os.close(fd)


def test_case_rule_no_cased_names_uses_default(realdir):
    touch(realdir / "123"); touch(realdir / "4-5_6")
    fd = sysops.open_dir(B(realdir))
    try:
        listing = dict(sysops.list_dir(fd))
        assert detect_case_rule(fd, listing, CaseRule.UNKNOWN) is CaseRule.UNKNOWN
        assert detect_case_rule(fd, listing, CaseRule.SENSITIVE) is CaseRule.SENSITIVE
    finally:
        os.close(fd)


def test_keys():
    assert name_key(b"A.txt", CaseRule.SENSITIVE) != name_key(b"a.txt", CaseRule.SENSITIVE)
    assert name_key(b"A.txt", CaseRule.INSENSITIVE) == name_key(b"a.txt", CaseRule.INSENSITIVE)
    nfc, nfd = "é".encode(), "é".encode()
    assert name_key(nfc, CaseRule.INSENSITIVE) == name_key(nfd, CaseRule.INSENSITIVE)
    assert name_key(nfc, CaseRule.UNKNOWN) == name_key(nfd, CaseRule.UNKNOWN)
    assert broad_key("Straße") == broad_key("STRASSE")
    assert key_rule_for(CaseRule.SENSITIVE, NameRules.WINDOWS) is CaseRule.INSENSITIVE
    assert key_rule_for(CaseRule.SENSITIVE, NameRules.POSIX) is CaseRule.SENSITIVE


def test_mountinfo_unescape(tmp_path):
    line = b"36 25 0:31 / /mnt/with\\040space rw - ext4 /dev/sdz1 rw\n"
    p = tmp_path / "mi"
    p.write_bytes(line)
    from batch_name_edit.engine.fsinfo import read_mountinfo
    m = read_mountinfo(str(p))[36]
    assert m.mountpoint == b"/mnt/with space" and m.fstype == "ext4" and m.source == "/dev/sdz1"


def test_fsinfo_refuses_unlisted_type(monkeypatch, realdir):
    from batch_name_edit.engine import fsinfo as fi
    info = FsInfo()
    mid = sysops.statx(sysops.open_dir(B(realdir)), b"").mnt_id
    m = info.mounts[mid]
    info.mounts[mid] = fi.MountEntry(m.mount_id, m.parent_id, m.majmin, m.root, m.mountpoint,
                                     m.options, "fuse.sshfs", "host:/x", m.super_options)
    snap = scan.scan_folder(B(realdir), fsinfo=info)
    vol = snap.dirs[0].volume
    assert not vol.allowlisted and "FUSE" in vol.refusal


def test_items_path_spelled_differently_from_disk_is_refused(tmp_path, monkeypatch):
    """M6 review: on a case-insensitive folder, statx finds 'FOO.TXT' when the disk holds
    'foo.txt'. Planning with a name that is not the one on disk is refused, with a hint."""
    touch(tmp_path / "foo.txt")
    real = sysops.statx
    monkeypatch.setattr(scan.sysops, "statx", lambda fd, n, *a, **k: real(fd, n.lower(), *a, **k))
    with pytest.raises(scan.ScanError, match="exact spelling.*'foo.txt'"):
        scan.scan_items([B(tmp_path / "FOO.TXT")])
    assert scan.scan_items([B(tmp_path / "foo.txt")]).entries[0].name == b"foo.txt"

import errno
import os

import pytest

from batch_name_edit.engine import sysops

pytestmark = pytest.mark.realfs


def _dirfd(path):
    return sysops.open_dir(os.fsencode(str(path)))


def _write(path, data: bytes):
    with open(path, "wb") as f:
        f.write(data)


def _read(path) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def test_rename_to_free_name(realdir):
    _write(realdir / "a", b"A")
    ino = os.lstat(realdir / "a").st_ino
    fd = _dirfd(realdir)
    try:
        sysops.rename_noreplace(fd, b"a", b"b")
    finally:
        os.close(fd)
    assert not (realdir / "a").exists()
    assert _read(realdir / "b") == b"A"
    assert os.lstat(realdir / "b").st_ino == ino


@pytest.mark.parametrize("target_kind", ["file", "dir", "symlink", "hardlink_same_inode"])
def test_existing_target_is_never_replaced(realdir, target_kind):
    _write(realdir / "src", b"SOURCE")
    tgt = realdir / "tgt"
    if target_kind == "file":
        _write(tgt, b"TARGET")
    elif target_kind == "dir":
        tgt.mkdir()
        _write(tgt / "inside", b"KEEP")
    elif target_kind == "symlink":
        os.symlink("nowhere", tgt)
    else:
        os.link(realdir / "src", tgt)  # second name for the same inode
    before = os.lstat(tgt)
    fd = _dirfd(realdir)
    try:
        with pytest.raises(OSError) as ei:
            sysops.rename_noreplace(fd, b"src", b"tgt")
    finally:
        os.close(fd)
    assert ei.value.errno == errno.EEXIST
    after = os.lstat(tgt)
    assert (after.st_ino, after.st_mode, after.st_size, after.st_mtime_ns) == (
        before.st_ino, before.st_mode, before.st_size, before.st_mtime_ns)
    assert _read(realdir / "src") == b"SOURCE"
    if target_kind == "file":
        assert _read(tgt) == b"TARGET"
    if target_kind == "dir":
        assert _read(tgt / "inside") == b"KEEP"
    if target_kind == "symlink":
        assert os.readlink(tgt) == "nowhere"


@pytest.mark.parametrize("bad", [b"", b".", b"..", b"a/b", b"a\0b", "str"])
def test_rename_rejects_non_components(realdir, bad):
    _write(realdir / "a", b"")
    fd = _dirfd(realdir)
    try:
        with pytest.raises((ValueError, TypeError)):
            sysops.rename_noreplace(fd, b"a", bad)
        with pytest.raises((ValueError, TypeError)):
            sysops.rename_noreplace(fd, bad, b"z")
    finally:
        os.close(fd)
    assert (realdir / "a").exists()


def test_statx_does_not_follow_symlinks(realdir):
    _write(realdir / "real", b"12345")
    os.symlink("real", realdir / "link")
    fd = _dirfd(realdir)
    try:
        st = sysops.statx(fd, b"link")
        assert st.is_symlink
        assert st.ino == os.lstat(realdir / "link").st_ino
        st2 = sysops.statx(fd, b"real")
        assert st2.is_reg and st2.size == 5
        assert st2.dev == os.lstat(realdir / "real").st_dev
        assert st2.mtime_ns == os.lstat(realdir / "real").st_mtime_ns
        self_st = sysops.statx(fd, b"")
        assert self_st.is_dir and self_st.ino == os.lstat(realdir).st_ino
        assert sysops.statx_or_none(fd, b"missing") is None
    finally:
        os.close(fd)


def test_open_dir_refuses_symlink_last_component(realdir):
    (realdir / "d").mkdir()
    os.symlink("d", realdir / "ld")
    with pytest.raises(OSError) as ei:
        sysops.open_dir(os.fsencode(str(realdir / "ld")))
    assert ei.value.errno in (errno.ELOOP, errno.ENOTDIR)


def test_list_dir_bytes_round_trip_and_repeatable(realdir):
    odd = b"caf\xe9-not-utf8"
    fd = _dirfd(realdir)
    try:
        os.close(os.open(odd, os.O_CREAT | os.O_WRONLY, dir_fd=fd))
        (realdir / "sub").mkdir()
        os.symlink("sub", realdir / "lnk")
        first = sorted(sysops.list_dir(fd))
        second = sorted(sysops.list_dir(fd))
    finally:
        os.close(fd)
    assert first == second
    assert (odd, "file") in first
    assert (b"sub", "dir") in first
    assert (b"lnk", "symlink") in first


def test_dir_fd_supports_fsync_and_ioctl(realdir):
    fd = _dirfd(realdir)
    try:
        sysops.fsync_dir(fd)
        assert sysops.dir_is_casefolded(fd) in (False, None)
    finally:
        os.close(fd)


def test_o_path_descriptor_would_break_fsync(realdir):
    # Documents why directories are never opened with O_PATH (review finding 3).
    fd = os.open(realdir, os.O_PATH | os.O_DIRECTORY)
    try:
        with pytest.raises(OSError) as ei:
            os.fsync(fd)
        assert ei.value.errno == errno.EBADF
    finally:
        os.close(fd)


def test_fallocate_keep_size_does_not_grow_file(realdir):
    p = realdir / "journal"
    _write(p, b"line\n")
    fd = os.open(p, os.O_RDWR)
    try:
        sysops.fallocate_keep_size(fd, 1 << 20)
        assert os.fstat(fd).st_size == 5
        os.lseek(fd, 0, os.SEEK_END)
        os.write(fd, b"next\n")
    finally:
        os.close(fd)
    assert _read(p) == b"line\nnext\n"


def test_renameat2_flag_constant():
    assert sysops.RENAME_NOREPLACE == 1

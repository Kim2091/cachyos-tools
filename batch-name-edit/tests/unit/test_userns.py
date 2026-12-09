"""Tier C: rootless user+mount namespace fixtures (casefold tmpfs, nested mount points).

Each test runs a small script inside ``unshare -Urm`` so the mounts vanish with the process.
Skipped when user namespaces are unavailable.
"""
import json
import os
import shutil
import subprocess
import sys
import textwrap

import pytest

SRC = os.path.join(os.path.dirname(__file__), "..", "..", "src")


def _userns_ok() -> bool:
    if not shutil.which("unshare"):
        return False
    r = subprocess.run(["unshare", "-Urm", "true"], capture_output=True)
    return r.returncode == 0


pytestmark = pytest.mark.skipif(not _userns_ok(), reason="user namespaces unavailable")


def run_ns(body: str, tmp_path) -> dict:
    script = textwrap.dedent("""
        import json, os, subprocess, sys
        sys.path.insert(0, %r)
        from batch_name_edit.engine import scan, sysops
        from batch_name_edit.engine.fsinfo import FsInfo, detect_case_rule
        from batch_name_edit.engine.model import CaseRule, Kind
        ROOT = %r
        def sh(*a):
            subprocess.run(a, check=True)
        out = {}
    """) % (os.path.abspath(SRC), str(tmp_path / "ns")) + textwrap.dedent(body) + "\nprint(json.dumps(out))\n"
    (tmp_path / "ns").mkdir()
    r = subprocess.run(["unshare", "-Urm", sys.executable, "-I", "-c", script],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0 and "casefold" in r.stderr and "mount" in r.stderr:
        pytest.skip("casefold tmpfs not supported by this kernel")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_casefold_tmpfs_dir_is_insensitive(tmp_path):
    out = run_ns("""
        sh("mount", "-t", "tmpfs", "-o", "casefold", "none", ROOT)
        os.mkdir(ROOT + "/cf"); sh("chattr", "+F", ROOT + "/cf")
        os.mkdir(ROOT + "/plain")
        for d in ("cf", "plain"):
            open(ROOT + "/" + d + "/Photo.JPG", "wb").close()
            snap = scan.scan_folder(os.fsencode(ROOT + "/" + d))
            out[d] = [snap.dirs[0].case_rule.name, snap.dirs[0].key_rule.name, snap.dirs[0].volume.fstype]
        fd = sysops.open_dir(os.fsencode(ROOT + "/cf"))
        out["flag"] = sysops.dir_is_casefolded(fd)
        # the kernel itself: a case-only rename onto the same key is refused, original intact
        try:
            sysops.rename_noreplace(fd, b"Photo.JPG", b"photo.jpg"); out["rename"] = "done"
        except OSError as e:
            out["rename"] = e.errno
        out["after"] = sorted(n.decode() for n, _ in sysops.list_dir(fd))
    """, tmp_path)
    assert out["cf"][:2] == ["INSENSITIVE", "INSENSITIVE"] and out["cf"][2] == "tmpfs"
    assert out["plain"][:2] == ["SENSITIVE", "SENSITIVE"]
    assert out["flag"] is True
    assert out["rename"] == 17  # EEXIST
    assert out["after"] == ["Photo.JPG"]


def test_casefold_dir_without_cased_names_still_insensitive(tmp_path):
    out = run_ns("""
        sh("mount", "-t", "tmpfs", "-o", "casefold", "none", ROOT)
        os.mkdir(ROOT + "/cf"); sh("chattr", "+F", ROOT + "/cf")
        open(ROOT + "/cf/123", "wb").close()
        snap = scan.scan_folder(os.fsencode(ROOT + "/cf"))
        out["rule"] = snap.dirs[0].case_rule.name
    """, tmp_path)
    assert out["rule"] == "INSENSITIVE"


def test_mount_points_are_flagged_and_never_entered(tmp_path):
    out = run_ns("""
        os.makedirs(ROOT + "/tree/sub/mnt")
        open(ROOT + "/tree/sub/keep.txt", "wb").close()
        sh("mount", "-t", "tmpfs", "none", ROOT + "/tree/sub/mnt")
        open(ROOT + "/tree/sub/mnt/inside.txt", "wb").close()
        snap = scan.scan_folder(os.fsencode(ROOT + "/tree"), scan.ScanOptions(recursive=True))
        out["entries"] = sorted([e.rel_dir.decode(), e.name.decode(), e.is_mountpoint, e.has_mount_below]
                                for e in snap.entries)
        out["notices"] = snap.notices
        items = scan.scan_items([os.fsencode(ROOT + "/tree/sub/mnt")])
        out["item"] = [items.entries[0].name.decode(), items.entries[0].is_mountpoint]
    """, tmp_path)
    assert ["sub", "mnt", True, False] in out["entries"]
    assert ["", "sub", False, True] in out["entries"]
    assert not any(e[1] == "inside.txt" for e in out["entries"])
    assert out["item"] == ["mnt", True]


def test_same_folder_named_through_a_bind_mount_is_one_folder_and_no_mount_point(tmp_path):
    out = run_ns("""
        os.makedirs(ROOT + "/data"); os.makedirs(ROOT + "/alias")
        for n in ("a", "b"):
            open(ROOT + "/data/" + n, "wb").close()
        sh("mount", "--bind", ROOT + "/data", ROOT + "/alias")
        snap = scan.scan_items([os.fsencode(ROOT + p) for p in ("/data/a", "/alias/a", "/alias/b")])
        out["entries"] = [[e.name.decode(), e.dir_id, e.is_mountpoint] for e in snap.entries]
        out["dirs"] = len(snap.dirs)
        snap = scan.scan_items([os.fsencode(ROOT + p) for p in ("/alias/b", "/data/a")])
        out["entries2"] = [[e.name.decode(), e.dir_id, e.is_mountpoint] for e in snap.entries]
    """, tmp_path)
    assert out["dirs"] == 1
    assert out["entries"] == [["a", 0, False], ["b", 0, False]]
    assert out["entries2"] == [["b", 0, False], ["a", 0, False]]


CLI_NS = textwrap.dedent("""
    import base64
    env = dict(os.environ, PYTHONPATH=%r, XDG_STATE_HOME=ROOT + "/home/.local/state", HOME=ROOT + "/home")
    for k in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "BNE_FAULT", "BNE_TESTING"):
        env.pop(k, None)
    os.makedirs(ROOT + "/home")
    def cli(*a):
        # a nested user namespace maps us back to the normal user: the CLI refuses root
        r = subprocess.run(["unshare", "--user", "--map-user=" + str(UID), "--map-group=" + str(GID),
                            sys.executable, "-m", "batch_name_edit.cli.main", *a], env=env,
                           capture_output=True, text=True, timeout=60)
        return [r.returncode, r.stdout, r.stderr]
    def batch_id(r):
        import re
        m = re.search(r"batch ([0-9a-f-]{36})", r[1])
        return m.group(1) if m else "no-batch-id: " + r[1] + r[2]
    def ls(p):
        return sorted(os.listdir(p))
""") % os.path.abspath(SRC) + "UID, GID = %d, %d\n" % (os.getuid(), os.getgid())


def test_cli_rename_through_a_bind_mount_alias_and_undo(tmp_path):
    out = run_ns(CLI_NS + textwrap.dedent("""
        os.makedirs(ROOT + "/data"); os.makedirs(ROOT + "/alias")
        for n in ("a", "b"):
            with open(ROOT + "/data/" + n, "wb") as f:
                f.write(n.encode())
        sh("mount", "--bind", ROOT + "/data", ROOT + "/alias")
        r = cli("rename", "--yes", "--step=add:suffix=_x", ROOT + "/data/a", ROOT + "/alias/a", ROOT + "/alias/b")
        out["rename"] = r[0]; out["after"] = ls(ROOT + "/data")
        u = cli("undo", "--yes", batch_id(r))
        out["undo"] = u[0]; out["back"] = ls(ROOT + "/data"); out["err"] = r[2] + u[2]
    """), tmp_path)
    assert out["rename"] == 0, out["err"]
    assert out["after"] == ["a_x", "b_x"]
    assert out["undo"] == 0 and out["back"] == ["a", "b"], out["err"]


def test_cli_folder_with_a_mount_inside_needs_ack_and_the_mount_moves_with_it(tmp_path):
    out = run_ns(CLI_NS + textwrap.dedent("""
        os.makedirs(ROOT + "/data/album/mnt")
        sh("mount", "-t", "tmpfs", "none", ROOT + "/data/album/mnt")
        with open(ROOT + "/data/album/mnt/inside", "wb") as f:
            f.write(b"i")
        r = cli("rename", "--yes", "--step=add:suffix=_x", ROOT + "/data/album")
        out["no_ack"] = [r[0], "MOUNT_BELOW" in r[2], ls(ROOT + "/data")]
        r = cli("rename", "--yes", "--ack", "MOUNT_BELOW", "--step=add:suffix=_x", ROOT + "/data/album")
        out["ack"] = [r[0], ls(ROOT + "/data")]
        out["inside"] = os.path.exists(ROOT + "/data/album_x/mnt/inside")
        u = cli("undo", "--yes", batch_id(r))
        out["undo"] = [u[0], ls(ROOT + "/data"), os.path.exists(ROOT + "/data/album/mnt/inside")]
        out["err"] = r[2] + u[2]
    """), tmp_path)
    assert out["no_ack"] == [2, True, ["album"]]
    assert out["ack"] == [0, ["album_x"]], out["err"]
    assert out["inside"]
    assert out["undo"] == [0, ["album"], True], out["err"]


def test_cli_mount_point_item_is_refused_and_nothing_moves(tmp_path):
    out = run_ns(CLI_NS + textwrap.dedent("""
        os.makedirs(ROOT + "/data/mnt")
        with open(ROOT + "/data/keep", "wb") as f:
            f.write(b"k")
        sh("mount", "-t", "tmpfs", "none", ROOT + "/data/mnt")
        r = cli("rename", "--yes", "--step=add:suffix=_x", ROOT + "/data/mnt", ROOT + "/data/keep")
        out["r"] = [r[0], "IS_MOUNTPOINT" in r[1] + r[2] or "mount point" in r[1] + r[2], ls(ROOT + "/data")]
    """), tmp_path)
    assert out["r"] == [2, True, ["keep", "mnt"]]

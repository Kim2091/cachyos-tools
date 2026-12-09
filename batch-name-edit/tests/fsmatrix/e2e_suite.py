"""End-to-end suite on one mounted test filesystem (PLAN §6.4, Tier D, M6). Run by run.sh only.

Environment (set by run.sh):
  BNE_FSM_ROOT   an empty directory on the filesystem under test (created by run.sh)
  BNE_FSM_LABEL  e.g. ext4, vfat-A
  BNE_FSM_PHASE  main | prep-remount | post-remount | prep-wrongvol | post-wrongvol | post-rightvol |
                 immutable-setup | immutable-check
  BNE_FSM_STATE  a JSON file carrying facts from a prep phase to its post phase
  HOME / XDG_STATE_HOME  stand-ins (the mounts live under ~/.cache, which the app protects)

Every test drives the real CLI in a subprocess, as a user would.
"""
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
ROOT = Path(os.environ.get("BNE_FSM_ROOT", "/nonexistent"))
LABEL = os.environ.get("BNE_FSM_LABEL", "?")
PHASE = os.environ.get("BNE_FSM_PHASE", "main")
STATE = Path(os.environ.get("BNE_FSM_STATE", "/nonexistent"))
FAT = LABEL.split("-")[0] in ("vfat", "exfat")             # no modes, no links, WEAK identity, Windows names
WINDOWS_NAMES = FAT or LABEL.startswith("ntfs3")
FOLDING = FAT or LABEL == "ext4-casefold"
WEAK = FAT

pytestmark = pytest.mark.skipif(not ROOT.is_dir(), reason="run by tests/fsmatrix/run.sh only")
CLI = [sys.executable, "-m", "batch_name_edit.cli.main"]


def phase(name):
    return pytest.mark.skipif(PHASE != name, reason=f"phase {name}")


def cli(*args, fault=None, cwd=None):
    env = dict(os.environ, PYTHONPATH=str(REPO / "src"), PYTHONDONTWRITEBYTECODE="1")
    env.pop("BNE_FAULT", None)
    if fault:
        env.update(BNE_TESTING="1", BNE_FAULT=fault)
    pre = ["--allow-root"] if os.environ.get("BNE_FSM_USERNS") == "1" else []   # local rootless namespace runs only
    return subprocess.run(CLI + pre + [str(a) for a in args], env=env, capture_output=True, text=True, timeout=300,
                          cwd=cwd)


def tree(d: Path) -> dict:
    out = {}
    for dp, dns, fns in os.walk(d):
        for n in dns + fns:
            p = os.path.join(dp, n)
            c = b""
            if os.path.isfile(p) and not os.path.islink(p):
                with open(p, "rb") as f:
                    c = f.read()
            out[os.path.relpath(p, d)] = c
    return out


def fresh(name: str, *names: str) -> Path:
    d = ROOT / name
    d.mkdir()
    for n in names:
        p = d / n
        if n.endswith("/"):
            p.mkdir(parents=True, exist_ok=True)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(("content of " + n).encode())
    return d


def ok(r, code=0):
    assert r.returncode == code, f"exit {r.returncode}\n{r.stdout}\n{r.stderr}"
    return r


def acks_for(r) -> str:
    return r.stderr.split("--ack ")[1].split()[0] if "--ack " in r.stderr else ""


def acked(*args, fault=None, cwd=None):
    """Run a command; if it asks for an acknowledgement (e.g. FS_NOT_JOURNALED on FAT), give exactly that one."""
    r = cli(*args, fault=fault, cwd=cwd)
    if r.returncode == 2 and "--ack" in r.stderr:
        r = cli(*args, "--ack", acks_for(r), fault=fault, cwd=cwd)
    return r


def rename(*args, fault=None):
    return acked("rename", "--yes", *args, fault=fault)


def undo(*args):
    return acked("undo", "--yes", *args)


def newest_batch() -> str:
    return json.loads(ok(cli("history", "--json")).stdout.splitlines()[0])["batch_id"]


# --- main phase -----------------------------------------------------------------------------------


@phase("main")
def test_rename_undo_redo_nested():
    d = fresh("basic", "a.txt", "b.txt", "sub/x.txt", "sub/deep/y.txt")
    before = tree(d)
    ok(rename("--in", d, "-r", "--both", "--step=case:mode=upper"))
    assert set(tree(d)) == {"A.txt", "B.txt", "SUB", "SUB/X.txt", "SUB/DEEP", "SUB/DEEP/Y.txt"}   # stems only
    ok(undo())
    assert tree(d) == before
    ok(undo())                                        # redo
    assert "SUB/DEEP/Y.txt" in tree(d)


@phase("main")
def test_swap_and_cycle_through_a_temp_name(tmp_path):
    d = fresh("swap", "a", "b", "c", "keep")
    before = tree(d)
    (tmp_path / "p.txt").write_text("a|b\nb|c\nc|a\n")
    ok(acked("pairs", tmp_path / "p.txt", "--yes", cwd=d))
    t = tree(d)
    assert t["b"] == before["a"] and t["c"] == before["b"] and t["a"] == before["c"] and t["keep"] == before["keep"]
    assert not any("batch-name-edit-tmp" in n for n in t)
    ok(undo())
    assert tree(d) == before


@phase("main")
def test_case_only_rename():
    d = fresh("case", "photo.jpg", "Other.JPG")
    ok(rename("--in", d, "--step=extension:mode=upper"))
    assert set(tree(d)) == {"photo.JPG", "Other.JPG"}
    ok(rename("--in", d, "--step=case:mode=upper"))
    assert set(tree(d)) == {"PHOTO.JPG", "OTHER.JPG"}
    ok(undo())                                        # the newest batch: back to photo.JPG / Other.JPG
    assert set(tree(d)) == {"photo.JPG", "Other.JPG"}


@phase("main")
def test_collision_by_case_is_an_error_where_case_is_ignored():
    d = fresh("collide", "a", "B")
    before = tree(d)
    r = rename(d / "a", "--step=name:mode=fixed,text=b")     # acknowledges NAME_LOOKALIKE where it is only a warning
    if FOLDING or WINDOWS_NAMES:      # ntfs3 is checked as case-insensitive (Windows will be)
        ok(r, 2)
        assert tree(d) == before
    else:
        ok(r)
        assert set(tree(d)) == {"b", "B"}


@phase("main")
def test_windows_names_are_refused_where_they_apply():
    d = fresh("winnames", "a", "b")
    before = tree(d)
    r1 = rename(d / "a", "--step=name:mode=fixed,text=x:y")          # acks given, so a 2 is the name refusal
    r2 = rename(d / "b", "--step=add:suffix=.")     # vfat/exfat would drop the dot
    if WINDOWS_NAMES:
        for r in (r1, r2):
            ok(r, 2)
            assert "needs acknowledgement" not in r.stderr, r.stderr
        assert tree(d) == before
    else:
        ok(r1)


@phase("main")
@pytest.mark.parametrize("fault,action", [("after_op_write@2=kill", "--rollback"), ("after_rename@3=kill", "--finish"),
                                          ("after_ok@1=kill", "--rollback"), ("before_state=kill", "--finish")])
def test_sigkill_then_recover(fault, action):
    d = fresh("kill-" + fault.split("@")[0].split("=")[0] + action, "a", "b", "c", "d/", "d/e")
    before = tree(d)
    r = rename("--in", d, "--both", "--step=add:suffix=_k", fault=fault)
    assert r.returncode == -signal.SIGKILL, r.stdout + r.stderr
    ok(cli("rename", "--yes", d / "a", "--step=add:suffix=_z"), 5)
    ok(cli("recover", "--list"))
    ok(cli("recover", action, "--yes"))
    t = tree(d)
    if action == "--rollback":
        assert t == before
    else:
        assert set(t) == {"a_k", "b_k", "c_k", "d_k", "d_k/e"}
        assert t["a_k"] == before["a"]


@phase("main")
def test_sigterm_stops_at_a_safe_point():
    d = fresh("sigterm", *"abcdef")
    r = rename("--in", d, "--step=add:suffix=_t", fault="after_ok@2=sigterm")
    ok(r, 4)
    ok(cli("recover", "--rollback", "--yes"))
    assert set(tree(d)) == set("abcdef")


@phase("main")
@pytest.mark.skipif(FAT or os.geteuid() == 0, reason="vfat/exfat have no per-file permissions; root ignores them")
def test_read_only_folder_fails_cleanly():
    d = fresh("ro", "a", "b")
    before = tree(d)
    os.chmod(d, 0o555)
    try:
        r = rename("--in", d, "--step=add:suffix=_r")
        assert r.returncode in (2, 3), r.stdout + r.stderr
        assert tree(d) == before
    finally:
        os.chmod(d, 0o755)


@phase("main")
def test_export_sh_undo_matches(tmp_path):
    d = fresh("export", "a", "b", "s/t")
    before = tree(d)
    ok(rename("--in", d, "--both", "--step=add:prefix=x_"))
    bid = newest_batch()
    script = tmp_path / "u.sh"
    script.write_text(ok(cli("journal", "export-sh", bid, "--undo")).stdout)
    assert subprocess.run(["sh", str(script)], timeout=60).returncode == 0
    assert tree(d) == before


# --- remount: undo and recovery survive it (inode numbers may change on WEAK filesystems) -----------


def links(d: Path) -> dict:
    """name -> (inode, link count, content) for the top level of d."""
    out = {}
    for n in os.listdir(d):
        st = os.lstat(d / n)
        out[n] = (st.st_ino, st.st_nlink, (d / n).read_bytes() if (d / n).is_file() else b"")
    return out


@phase("main")
@pytest.mark.skipif(FAT, reason="vfat/exfat have no hard links")
def test_swapping_two_links_to_one_file_goes_through_a_temp_name(tmp_path):
    d = fresh("hl-swap", "a", "c")
    os.link(d / "a", d / "b")
    before = links(d)
    assert before["a"][0] == before["b"][0] and before["a"][1] == 2
    (tmp_path / "p.txt").write_text("a|b\nb|a\nc|d\n")
    ok(acked("pairs", tmp_path / "p.txt", "--yes", cwd=d))
    after = links(d)
    assert set(after) == {"a", "b", "d"} and after["a"][0] == after["b"][0] == before["a"][0]
    assert after["a"][1] == 2 and after["d"] == before["c"]
    assert not any("batch-name-edit-tmp" in n for n in after)
    ok(undo())
    assert links(d) == before


@phase("main")
@pytest.mark.skipif(FAT, reason="vfat/exfat have no hard links")
def test_chain_over_two_links_to_one_file(tmp_path):
    d = fresh("hl-chain", "a")
    os.link(d / "a", d / "b")
    before = links(d)
    (tmp_path / "p.txt").write_text("b|c\na|b\n")
    ok(acked("pairs", tmp_path / "p.txt", "--yes", cwd=d))
    after = links(d)
    assert set(after) == {"b", "c"} and after["b"][0] == after["c"][0] == before["a"][0] and after["b"][1] == 2
    ok(undo())
    assert links(d) == before


@phase("main")
@pytest.mark.skipif(FAT, reason="vfat/exfat have no hard links")
def test_link_outside_the_batch_is_never_touched():
    d = fresh("hl-out", "a", "other/")
    os.link(d / "a", d / "other" / "a2")
    ino = os.lstat(d / "a").st_ino
    ok(rename(d / "a", "--step=add:suffix=_x"))
    assert os.lstat(d / "a_x").st_ino == ino and os.lstat(d / "a_x").st_nlink == 2
    assert os.lstat(d / "other" / "a2").st_ino == ino and not (d / "a").exists()
    ok(undo())
    assert os.lstat(d / "a").st_ino == ino and os.lstat(d / "other" / "a2").st_ino == ino


@phase("prep-remount")
def test_prep_remount():
    d = fresh("remount", "a", "b", "c", "f/", "f/g")
    before = tree(d)
    ok(rename("--in", d, "--both", "--step=add:suffix=_m"))
    k = fresh("remount-kill", "p", "q", "r")
    kbefore = tree(k)
    r = rename("--in", k, "--step=add:suffix=_m", fault="after_ok@2=kill")
    assert r.returncode == -signal.SIGKILL
    STATE.write_text(json.dumps({"before": before, "kbefore": kbefore}, default=lambda b: b.decode("latin-1")))


@phase("post-remount")
def test_post_remount_recover_then_undo():
    st = json.loads(STATE.read_text())
    ok(cli("recover", "--rollback", "--yes"))
    assert {k: v.decode("latin-1") for k, v in tree(ROOT / "remount-kill").items()} == st["kbefore"]
    ok(undo())
    assert {k: v.decode("latin-1") for k, v in tree(ROOT / "remount").items()} == st["before"]


# --- a different drive at the same place (removable media) -------------------------------------------------


@phase("prep-wrongvol")
def test_prep_wrongvol():
    d = fresh("wrongvol", "a", "b")
    ok(rename("--in", d, "--step=add:suffix=_w"))
    STATE.write_text(json.dumps({"batch": newest_batch()}))


@phase("post-wrongvol")
def test_undo_refuses_on_a_different_drive():
    st = json.loads(STATE.read_text())
    (ROOT / "wrongvol").mkdir(exist_ok=True)
    for n in ("a_w", "b_w"):
        (ROOT / "wrongvol" / n).write_bytes(b"other drive " + n.encode())
    r = undo(st["batch"][:8])
    assert r.returncode == 2, r.stdout + r.stderr
    assert "drive" in r.stderr or "not the folder" in r.stderr or "changed" in r.stderr
    assert sorted(os.listdir(ROOT / "wrongvol")) == ["a_w", "b_w"]


@phase("post-rightvol")
def test_undo_works_when_the_right_drive_is_back():
    st = json.loads(STATE.read_text())
    ok(undo(st["batch"][:8]))
    assert sorted(os.listdir(ROOT / "wrongvol")) == ["a", "b"]


# --- immutable file (chattr +i is set by run.sh with sudo) ------------------------------------------------


@phase("immutable-setup")
def test_immutable_setup():
    fresh("immutable", "a", "b", "c")


@phase("immutable-check")
def test_immutable_file_fails_and_rolls_back():
    d = ROOT / "immutable"
    before = tree(d)
    r = rename("--in", d, "--step=add:suffix=_i")
    assert r.returncode in (2, 3), r.stdout + r.stderr
    assert tree(d) == before

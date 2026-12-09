"""The CLI as a subprocess on real folders (tmpfs and the home filesystem): PLAN §3.3, §5.11, M6."""
import json
import os
import signal
import subprocess
import sys
import time

import pytest

from conftest import ROOT
from exec_helpers import real_tree

CLI = [sys.executable, "-m", "batch_name_edit.cli.main"]


@pytest.fixture
def env(tmp_path_factory):
    # HOME is a stand-in: the home-filesystem test root lives under ~/.cache, which the app
    # (rightly) protects as a hidden folder in the user's home.
    home = tmp_path_factory.mktemp("home")
    e = dict(os.environ, PYTHONPATH=str(ROOT / "src"), XDG_STATE_HOME=str(home / ".local" / "state"),
             HOME=str(home), PYTHONDONTWRITEBYTECODE="1")
    for k in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
        e.pop(k, None)
    e.pop("BNE_FAULT", None)
    e.pop("BNE_TESTING", None)
    return e


def cli(env, *args, fault=None, stdin=None, timeout=60, cwd=None):
    e = dict(env)
    if fault:
        e.update(BNE_TESTING="1", BNE_FAULT=fault)
    return subprocess.run(CLI + [str(a) for a in args], env=e, capture_output=True, text=True, timeout=timeout,
                          input=stdin, cwd=cwd)


def files(d, *names):
    for n in names:
        p = d / n
        if n.endswith("/"):
            p.mkdir(parents=True, exist_ok=True)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(n.encode())


ADD = "--step=add:suffix=_x"


# --- basics ---------------------------------------------------------------------------------------


def test_nothing_selected_is_a_usage_error(env, realdir):
    r = cli(env, "rename", "--yes", ADD)
    assert r.returncode == 1 and "nothing selected" in r.stderr


def test_preview_changes_nothing_and_json_is_parseable(env, realdir):
    files(realdir, "a.txt", "b.txt", "sub/")
    before = real_tree(realdir)
    r = cli(env, "preview", "--in", realdir, ADD)
    assert r.returncode == 0, r.stderr
    assert "a.txt  ->  " in r.stdout and "a_x.txt" in r.stdout and "sub" not in r.stdout   # files only by default
    r = cli(env, "preview", "--in", realdir, "--both", ADD, "--json")
    rows = [json.loads(x) for x in r.stdout.splitlines()]
    assert {x.get("new") for x in rows if x["t"] == "row"} == {"a_x.txt", "b_x.txt", "sub_x"}
    assert real_tree(realdir) == before


def test_rename_needs_a_terminal_or_yes(env, realdir):
    files(realdir, "a")
    before = real_tree(realdir)
    r = cli(env, "rename", realdir / "a", ADD)
    assert r.returncode == 1 and "--yes" in r.stderr and real_tree(realdir) == before


def test_rename_history_undo_redo(env, realdir):
    files(realdir, "a", "b", "c", "d/x")
    before = real_tree(realdir)
    r = cli(env, "rename", "--yes", "--in", realdir, "--both", ADD, "--ack", "MIXED_FILES_FOLDERS")
    assert r.returncode == 0, r.stderr + r.stdout
    assert set(real_tree(realdir)) == {b"a_x", b"b_x", b"c_x", b"d_x", b"d_x/x"}
    h = cli(env, "history", "--json")
    (e,) = [json.loads(x) for x in h.stdout.splitlines()]
    assert e["kind"] == "rename" and e["state"] == "complete" and e["items"] == 4
    r = cli(env, "undo", "--yes")
    assert r.returncode == 0, r.stderr
    assert real_tree(realdir) == before
    r = cli(env, "undo", e["batch_id"][:8], "--yes")
    assert r.returncode == 2 and "already undone" in r.stderr
    r = cli(env, "undo", "--yes")                      # the newest batch is the undo: redo
    assert r.returncode == 0, r.stderr
    assert set(real_tree(realdir)) == {b"a_x", b"b_x", b"c_x", b"d_x", b"d_x/x"}


def test_validation_error_exit_2_and_nothing_touched(env, realdir):
    files(realdir, "a", "b")
    before = real_tree(realdir)
    r = cli(env, "rename", "--yes", realdir / "a", realdir / "b", "--step=name:mode=fixed,text=same")
    assert r.returncode == 2, r.stdout + r.stderr
    assert real_tree(realdir) == before


def test_ack_required(env, realdir):
    files(realdir, "a")
    r = cli(env, "rename", "--yes", realdir / "a", "--step=add:prefix=.")
    assert r.returncode == 2 and "--ack" in r.stderr
    code = r.stderr.split("--ack ")[1].split()[0]
    r = cli(env, "rename", "--yes", realdir / "a", "--step=add:prefix=.", "--ack", code)
    assert r.returncode == 0, r.stderr
    assert set(real_tree(realdir)) == {b".a"}


def test_pairs_file(env, realdir):
    files(realdir, "a", "b", "c")
    (realdir / "pairs.txt").write_text("a|b\nb|a\nc|c2\nmissing|z\n")
    r = cli(env, "pairs", realdir / "pairs.txt", "--yes", cwd=realdir)
    assert r.returncode == 0, r.stderr + r.stdout
    assert "pair ignored" in r.stdout
    t = real_tree(realdir)
    assert t[b"a"][1] == b"b" and t[b"b"][1] == b"a" and t[b"c2"][1] == b"c"


def test_failure_rolls_back_exit_3(env, realdir):
    files(realdir, "a", "b", "c")
    before = real_tree(realdir)
    r = cli(env, "rename", "--yes", "--in", realdir, ADD, fault="before_rename@3=errno:EIO")
    assert r.returncode == 3, r.stdout + r.stderr
    assert "fully undone" in r.stdout and real_tree(realdir) == before


def test_on_error_stop_exit_4(env, realdir):
    files(realdir, "a", "b", "c")
    r = cli(env, "rename", "--yes", "--on-error", "stop", "--in", realdir, ADD, fault="before_rename@3=errno:EIO")
    assert r.returncode == 4 and " undo " in r.stdout        # a stopped batch is undone, not recovered
    assert len([n for n in real_tree(realdir) if n.endswith(b"_x")]) == 2


# --- kill, signals, recovery ---------------------------------------------------------------------------


@pytest.mark.parametrize("fault", ["after_op_write@2=kill", "after_rename@3=kill", "before_state=kill"])
def test_sigkill_blocks_new_batches_until_recovered(env, realdir, fault):
    files(realdir, "a", "b", "c", "d")
    before = real_tree(realdir)
    r = cli(env, "rename", "--yes", "--in", realdir, ADD, fault=fault)
    assert r.returncode == -signal.SIGKILL
    files(realdir / "other", "z")
    r = cli(env, "rename", "--yes", realdir / "other" / "z", ADD)
    assert r.returncode == 5 and "recover" in r.stderr
    r = cli(env, "undo", "--yes")
    assert r.returncode == 5
    r = cli(env, "recover", "--list")
    assert r.returncode == 0 and "options:" in r.stdout
    r = cli(env, "recover", "--rollback", "--yes")
    assert r.returncode == 0, r.stdout + r.stderr
    t = real_tree(realdir)
    del t[b"other"], t[b"other/z"]
    assert t == before
    assert cli(env, "rename", "--yes", realdir / "other" / "z", ADD).returncode == 0


@pytest.mark.parametrize("sig", ["sigint", "sigterm"])
def test_signal_stops_at_a_safe_point_exit_4(env, realdir, sig):
    files(realdir, *"abcdef")
    r = cli(env, "rename", "--yes", "--in", realdir, ADD, fault=f"after_ok@2={sig}")
    assert r.returncode == 4, r.stdout + r.stderr
    assert "interrupted" in r.stdout and "recover" in r.stdout
    r = cli(env, "recover", "--json")
    (f,) = [json.loads(x) for x in r.stdout.splitlines()]
    assert f["classification"] == "consistent"
    names = set(real_tree(realdir))
    assert names >= {b"a_x", b"b_x"} and b"f" in names       # stopped early: later items untouched


def test_set_aside_unblocks(env, realdir):
    files(realdir, "a", "b")
    r = cli(env, "rename", "--yes", "--in", realdir, ADD, fault="after_ok@1=kill")
    assert r.returncode == -signal.SIGKILL
    assert cli(env, "recover", "--set-aside").returncode == 0
    files(realdir / "o", "z")
    assert cli(env, "rename", "--yes", realdir / "o" / "z", ADD).returncode == 0
    r = cli(env, "recover", "--finish", "--yes")      # a set-aside batch can still be finished later
    assert r.returncode == 0, r.stdout + r.stderr
    assert {b"a_x", b"b_x"} <= set(real_tree(realdir))


# --- journal show / export-sh ---------------------------------------------------------------------------


def test_journal_show(env, realdir):
    files(realdir, "a")
    cli(env, "rename", "--yes", realdir / "a", ADD)
    bid = json.loads(cli(env, "history", "--json").stdout.splitlines()[0])["batch_id"]
    r = cli(env, "journal", "show", bid[:6])
    assert r.returncode == 0 and r.stdout.startswith("header") and "plan_end" in r.stdout and "state" in r.stdout


def test_export_sh_undo_equals_engine_undo(env, realdir, tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("scripts")
    files(realdir, "a", "b", "c", "d/x", "weird\x01name", "q")
    os.rename(realdir / "q", os.fsencode(str(realdir)) + b"/bad\xffbyte")
    before = real_tree(realdir)
    r = cli(env, "rename", "--yes", "--in", realdir, "--both", ADD)
    if r.returncode == 2 and "--ack" in r.stderr:
        codes = r.stderr.split("--ack ")[1].split()[0]
        r = cli(env, "rename", "--yes", "--in", realdir, "--both", "--ack", codes, ADD)
    assert r.returncode == 0, r.stdout + r.stderr
    bid = json.loads(cli(env, "history", "--json").stdout.splitlines()[0])["batch_id"]
    sh = cli(env, "journal", "export-sh", bid, "--undo")
    assert sh.returncode == 0
    assert sh.stdout.startswith("#!/bin/bash") and "$'" in sh.stdout
    script = tmp_path / "undo.sh"
    script.write_text(sh.stdout)
    p = subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    assert real_tree(realdir) == before
    # and the forward script redoes it
    fw = cli(env, "journal", "export-sh", bid).stdout
    script.write_text(fw)
    assert subprocess.run(["bash", str(script)], capture_output=True, timeout=60).returncode == 0
    assert b"a_x" in real_tree(realdir)


def test_export_sh_never_moves_into_an_existing_folder(env, realdir, tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("scripts")
    files(realdir, "a")
    cli(env, "rename", "--yes", realdir / "a", ADD)
    (realdir / "a").mkdir()                          # someone made a folder at the old name
    bid = json.loads(cli(env, "history", "--json").stdout.splitlines()[0])["batch_id"]
    script = tmp_path / "undo.sh"
    script.write_text(cli(env, "journal", "export-sh", bid, "--undo").stdout)
    p = subprocess.run(["sh", str(script)], capture_output=True, text=True, timeout=60)
    assert p.returncode == 1 and "stopped" in p.stderr
    assert (realdir / "a_x").is_file() and list((realdir / "a").iterdir()) == []


# --- exec --plan: the GUI path ---------------------------------------------------------------------------


def _pending_plan(env, path_items, steps=((("add", {"suffix": "_x"})),)):
    """Build and write a pending plan in the test process, with the CLI's state directory."""
    code = f"""
import os, sys
sys.path.insert(0, {str(ROOT / 'tests')!r})
from batch_name_edit.engine import api
from batch_name_edit.engine.model import Recipe, Step
res = api.preview_items({[os.fsencode(str(p)) for p in path_items]!r},
                        Recipe(tuple(Step(k, True, p) for k, p in {list(steps)!r})))
plan = api.plan(res, res.acks_needed())
print(os.fsdecode(api.write_pending_plan(plan)))
"""
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def _events(out):
    return [json.loads(x) for x in out.splitlines() if x.strip()]


def test_exec_plan_reports_progress_and_deletes_the_plan(env, realdir):
    files(realdir, "a", "b", "c")
    plan = _pending_plan(env, [realdir / "a", realdir / "b", realdir / "c"])
    r = cli(env, "exec", "--plan", plan)
    ev = _events(r.stdout)
    assert r.returncode == 0, r.stderr
    assert ev[0]["event"] == "started" and ev[-1]["event"] == "result" and ev[-1]["state"] == "complete"
    assert [e["done"] for e in ev if e["event"] == "progress"] == [1, 2, 3]
    assert not os.path.exists(plan)
    assert set(real_tree(realdir)) == {b"a_x", b"b_x", b"c_x"}


def test_exec_refuses_a_tampered_or_foreign_plan(env, realdir, tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("elsewhere")
    files(realdir, "a")
    plan = _pending_plan(env, [realdir / "a"])
    raw = open(plan, "rb").read().replace(b"a_x", b"a_y")
    open(plan, "wb").write(raw)
    r = cli(env, "exec", "--plan", plan)
    assert r.returncode == 2 and _events(r.stdout)[-1]["state"] == "refused"
    other = tmp_path / os.path.basename(plan)
    other.write_bytes(raw)
    os.chmod(other, 0o600)
    r = cli(env, "exec", "--plan", other)
    assert r.returncode == 2 and "pending directory" in _events(r.stdout)[-1]["refused"][0]
    assert set(real_tree(realdir)) == {b"a"}


def test_exec_never_runs_a_batch_twice(env, realdir):
    files(realdir, "a")
    plan = _pending_plan(env, [realdir / "a"])
    raw = open(plan, "rb").read()
    assert cli(env, "exec", "--plan", plan).returncode == 0
    open(plan, "wb").write(raw)                       # the same plan again
    os.chmod(plan, 0o600)
    (realdir / "a_x").rename(realdir / "a")
    r = cli(env, "exec", "--plan", plan)
    assert r.returncode == 2 and "journal" in _events(r.stdout)[-1]["refused"][0]


@pytest.mark.parametrize("answer,state,code", [("rollback", "rolled_back", 3), ("stop", "stopped", 4),
                                               ("retry", "complete", 0)])
def test_exec_control_channel_decisions(env, realdir, answer, state, code):
    files(realdir, "a", "b", "c")
    plan = _pending_plan(env, [realdir / "a", realdir / "b", realdir / "c"])
    e = dict(env, BNE_TESTING="1", BNE_FAULT="before_rename@2=errno:EIO")
    p = subprocess.Popen(CLI + ["exec", "--plan", plan], env=e, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         text=True)
    events = []
    for line in p.stdout:
        ev = json.loads(line)
        events.append(ev)
        if ev["event"] == "decision_needed":
            p.stdin.write(json.dumps({"decision": answer}) + "\n")
            p.stdin.flush()
    p.wait(timeout=60)
    assert p.returncode == code and events[-1]["state"] == state


def test_exec_control_channel_lost_means_rollback(env, realdir):
    files(realdir, "a", "b", "c")
    before = real_tree(realdir)
    plan = _pending_plan(env, [realdir / "a", realdir / "b", realdir / "c"])
    e = dict(env, BNE_TESTING="1", BNE_FAULT="before_rename@2=errno:EIO")
    p = subprocess.run(CLI + ["exec", "--plan", plan], env=e, stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, timeout=60)
    assert p.returncode == 3, p.stdout + p.stderr
    assert real_tree(realdir) == before


def test_exec_survives_its_reader_going_away(env, realdir):
    """The GUI dies mid-batch: stdout closes. The batch still finishes, nothing is lost."""
    files(realdir, *"abcdefgh")
    plan = _pending_plan(env, [realdir / n for n in "abcdefgh"])
    e = dict(env, BNE_TESTING="1", BNE_FAULT="after_ok@1=close_control")
    p = subprocess.Popen(CLI + ["exec", "--plan", plan], env=e, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    p.stdout.readline()
    p.stdout.close()
    p.stdin.close()
    assert p.wait(timeout=60) == 0
    assert set(real_tree(realdir)) == {n.encode() + b"_x" for n in "abcdefgh"}


def test_export_sh_of_a_swap_uses_the_temp_name(env, realdir, tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("scripts")
    files(realdir, "a", "b")
    before = real_tree(realdir)
    (tmp_path / "p.txt").write_text("a|b\nb|a\n")
    assert cli(env, "pairs", tmp_path / "p.txt", "--yes", cwd=realdir).returncode == 0
    bid = json.loads(cli(env, "history", "--json").stdout.splitlines()[0])["batch_id"]
    sh = cli(env, "journal", "export-sh", bid, "--undo").stdout
    assert sh.startswith("#!/bin/sh") and "batch-name-edit-tmp-" in sh
    (tmp_path / "u.sh").write_text(sh)
    assert subprocess.run(["sh", str(tmp_path / "u.sh")], timeout=60).returncode == 0
    assert real_tree(realdir) == before


def test_plain_undo_after_recovery_undoes_the_users_last_batch(env, realdir):
    """Recovery's put-back is a rollback of the interrupted batch, not "the newest undo"."""
    files(realdir, "a", "b")
    assert cli(env, "rename", "--yes", realdir / "a", ADD).returncode == 0          # a -> a_x
    r = cli(env, "rename", "--yes", realdir / "b", "--step=add:suffix=_y", fault="after_ok@1=kill")
    assert r.returncode == -signal.SIGKILL
    assert cli(env, "recover", "--rollback", "--yes").returncode == 0                # b_y -> b
    h = [json.loads(x) for x in cli(env, "history", "--json").stdout.splitlines()]
    assert h[0]["kind"] == "rollback"
    r = cli(env, "undo", "--yes")
    assert r.returncode == 0, r.stdout + r.stderr
    assert set(real_tree(realdir)) == {b"a", b"b"}


def test_pairs_with_no_existing_old_names_says_so_plainly(env, realdir, tmp_path_factory):
    p = tmp_path_factory.mktemp("pairs") / "p.txt"
    p.write_text("gone1|x\ngone2|y\n")
    r = cli(env, "pairs", p, "--yes", cwd=realdir)
    assert r.returncode == 1 and "none of the old names exist" in r.stderr and "n; o; n" not in r.stderr


@pytest.mark.parametrize("answer,state,code,names", [("rollback", "rolled_back", 3, {b"a", b"b", b"c"}),
                                                     ("stop", "stopped", 4, {b"a_x", b"b_x", b"c"})])
def test_exec_cancel_asks_then_obeys(env, realdir, answer, state, code, names):
    """SIGUSR1 (the window's Cancel) stops at the next safe point and asks; retry is not offered.
    SIGINT stays 'stop now' without asking (test_signals)."""
    files(realdir, "a", "b", "c")
    plan = _pending_plan(env, [realdir / "a", realdir / "b", realdir / "c"])
    e = dict(env, BNE_TESTING="1", BNE_FAULT="after_ok@2=sigusr1")
    p = subprocess.Popen(CLI + ["exec", "--plan", plan], env=e, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         text=True)
    asked = []
    for line in p.stdout:
        ev = json.loads(line)
        if ev["event"] == "decision_needed":
            asked.append(ev)
            p.stdin.write(json.dumps({"decision": answer}) + "\n")
            p.stdin.flush()
        last = ev
    p.wait(timeout=60)
    assert len(asked) == 1 and asked[0]["cancelled"] and asked[0]["choices"] == ["rollback", "stop"]
    assert p.returncode == code and last["state"] == state
    assert set(real_tree(realdir)) == names

"""Journal format (docs/journal-format.md)."""
import os

import pytest

from batch_name_edit.engine import journal
from exec_helpers import fake, plan_fake, run_fake


@pytest.fixture(autouse=True)
def state_home(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state")))


def test_line_crc_round_trip_and_detection():
    line = journal.encode_line({"t": "op", "n": 1, "s": 2, "rev": False})
    assert journal.decode_line(line.rstrip(b"\n")) == {"t": "op", "n": 1, "s": 2, "rev": False}
    bad = line.replace(b'"n":1', b'"n":7')
    with pytest.raises(ValueError):
        journal.decode_line(bad.rstrip(b"\n"))


def test_names_utf8_or_base64():
    r = {}
    journal.put(r, "old", "café".encode())
    journal.put(r, "new", b"bad\xff")
    assert r == {"old": "café", "new_b64": "YmFk/w=="}
    assert journal.get(r, "old") == "café".encode() and journal.get(r, "new") == b"bad\xff"


def test_full_journal_reads_back(tmp_path):
    fs = fake(["a", b"n\xffu"])
    plan = plan_fake(fs, pairs={"a": b"n\xffu", b"n\xffu": "a"})
    rep = run_fake(fs, plan)
    jd = journal.read(rep.journal_path)
    assert jd.plan_complete and not jd.torn_tail and jd.corrupt_line is None
    types = [r["t"] for r in jd.records]
    assert types[0] == "header" and "plan_end" in types and types[-1] == "state"
    assert types.index("plan_end") < types.index("op")
    h = jd.header
    assert h["batch_id"] == plan.batch_id and h["plan_hash"] == plan.plan_hash and h["kind"] == "rename"
    items = jd.of("item")
    assert any("old_b64" in r or "new_b64" in r for r in items)
    ops = jd.of("op")
    assert [o["n"] for o in ops] == list(range(1, len(plan.steps) + 1))
    assert jd.final_state == "complete"


def test_torn_tail_is_ignored_but_mid_file_damage_is_not(tmp_path):
    fs = fake(["a", "b"])
    rep = run_fake(fs, plan_fake(fs, [("add", {"prefix": "x"})]))
    raw = open(rep.journal_path, "rb").read()
    p = tmp_path / "j.jsonl"
    p.write_bytes(raw[:-7])                        # last line cut short
    jd = journal.read(os.fsencode(str(p)))
    assert jd.torn_tail and jd.corrupt_line is None and jd.plan_complete and jd.final_state is None
    lines = raw.split(b"\n")
    lines[2] = lines[2].replace(b'"t"', b'"T"', 1)  # damage inside the plan section
    p.write_bytes(b"\n".join(lines))
    jd = journal.read(os.fsencode(str(p)))
    assert jd.corrupt_line == 2 and jd.corrupt_in_plan and not jd.plan_complete
    lines = raw.split(b"\n")
    k = next(i for i, ln in enumerate(lines) if b'"t":"op"' in ln)
    lines[k] = lines[k][:-3] + b"9}"                # damage in the operation log
    p.write_bytes(b"\n".join(lines))
    jd = journal.read(os.fsencode(str(p)))
    assert jd.corrupt_line == k and not jd.corrupt_in_plan and jd.plan_complete


def test_journal_location_and_permissions():
    fs = fake(["a"])
    rep = run_fake(fs, plan_fake(fs, [("add", {"prefix": "x"})]))
    d = os.path.dirname(rep.journal_path)
    assert d.endswith(b"/batch-name-edit/journal") and os.stat(d).st_mode & 0o777 == 0o700
    with pytest.raises(ValueError):
        journal.journal_path("../../etc/passwd")


def test_plan_section_is_synced_before_the_journal_is_returned(monkeypatch):
    """I3 write-ahead: the whole plan section (to plan_end) and the journal folder are fsynced
    before create() returns, so before the executor can attempt step 1."""
    from batch_name_edit.engine import sysops
    calls = []
    real_fsync, real_dir = os.fsync, sysops.fsync_dir
    monkeypatch.setattr(journal.os, "fsync", lambda fd: calls.append(("fsync", os.fstat(fd).st_size)) or real_fsync(fd))
    monkeypatch.setattr(journal.sysops, "fsync_dir", lambda fd: calls.append(("dir", None)) or real_dir(fd))
    fs = fake(["a", "b"])
    plan = plan_fake(fs, [("add", {"prefix": "x"})])
    j = journal.Journal.create(plan)
    try:
        assert [c[0] for c in calls][:2] == ["fsync", "dir"]     # (fsync_dir itself calls os.fsync)
        assert journal.DURABLE[j.path] == j.size == calls[0][1]
        jd = journal.read(j.path)
        assert jd.plan_complete and jd.of("op") == []
    finally:
        j.close()

"""Window settings: atomic, private, tolerant of damage (PLAN §7.6)."""
import json
import os
import stat

from batch_name_edit.engine import settings as S


def test_round_trip_private_and_atomic(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    s = S.load()
    assert s == S.DEFAULTS
    s["split"] = [400, 300]
    S.remember(s, "mask", "*.jpg")
    S.remember(s, "mask", "*.png")
    S.remember(s, "mask", "*.jpg")
    S.save(s)
    d = tmp_path / "batch-name-edit"
    assert sorted(os.listdir(d)) == ["settings.json"]                  # no temp file left
    assert stat.S_IMODE(os.stat(d / "settings.json").st_mode) == 0o600
    got = S.load()
    assert got["split"] == [400, 300] and got["recent"]["mask"] == ["*.jpg", "*.png"]


def test_damaged_or_foreign_files_give_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    d = tmp_path / "batch-name-edit"
    d.mkdir()
    for bad in (b"\xff\xfe", b"{not json", b"[]", json.dumps({"schema": 9}).encode(),
                json.dumps({"schema": 1, "split": ["x"], "recent": {"mask": [1, "ok"]}}).encode()):
        (d / "settings.json").write_bytes(bad)
        s = S.load()
        assert s["split"] == [] and s["schema"] == 1
    assert S.load()["recent"]["mask"] == ["ok"]


def test_recent_entries_can_be_turned_off(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    s = S.load()
    s["recent_enabled"] = False
    S.remember(s, "path", "/x")
    assert s["recent"]["path"] == []


def test_symlinked_settings_file_is_not_followed(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    d = tmp_path / "batch-name-edit"
    d.mkdir()
    target = tmp_path / "elsewhere.json"
    target.write_text(json.dumps({"schema": 1, "split": [1]}))
    os.symlink(target, d / "settings.json")
    assert S.load()["split"] == []                                       # O_NOFOLLOW: not read


def test_steps_layout_takes_only_known_values(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    d = tmp_path / "batch-name-edit"
    d.mkdir()
    for value, expect in (("all", "all"), ("pages", "pages"), ("grid", "pages"), (1, "pages")):
        (d / "settings.json").write_text(json.dumps({"schema": 1, "steps_layout": value}))
        assert S.load()["steps_layout"] == expect

import json
import os

from batch_name_edit.cli.main import EXIT_OK, EXIT_USAGE, main
from batch_name_edit.engine import api


def test_fs_check_dir_file_and_link(realdir):
    (realdir / "d").mkdir()
    (realdir / "f").write_bytes(b"")
    os.symlink("d", realdir / "lnk")
    base = os.path.realpath(str(realdir))
    assert api.fs_check(os.fsencode(str(realdir / "d")))["folder"] == base + "/d"
    assert api.fs_check(os.fsencode(str(realdir / "f")))["folder"] == base
    # a symlink to a folder is reported as the item it is: its parent folder
    assert api.fs_check(os.fsencode(str(realdir / "lnk")))["folder"] == base
    assert api.fs_check(os.fsencode(str(realdir / "missing")))["folder"] == base
    r = api.fs_check(os.fsencode(str(realdir)))
    assert r["supported"] and r["allowlisted"] and r["refusal"] is None and r["evidence"]


def test_fs_check_unsupported_type():
    r = api.fs_check(b"/proc")
    assert not r["supported"] and "has not been tested" in r["refusal"]


def test_cli_fs_check_json(realdir, capsys):
    assert main(["fs-check", "--json", str(realdir)]) == EXIT_OK
    r = json.loads(capsys.readouterr().out)
    assert r["fstype"] in ("tmpfs", "btrfs")


def test_cli_fs_check_human_and_usage(realdir, capsys):
    assert main(["fs-check", str(realdir)]) == EXIT_OK
    assert "Supported:        yes" in capsys.readouterr().out
    assert main(["fs-check", str(realdir / "no" / "such")]) == EXIT_USAGE
    assert main([]) == EXIT_USAGE

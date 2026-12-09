"""Scanning must never open file contents nor trigger automounts (PLAN M1 acceptance)."""
import os
import re
import shutil
import subprocess
import sys

import pytest

SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "src"))

pytestmark = pytest.mark.skipif(not shutil.which("strace"), reason="strace not installed")


def test_scan_opens_only_directories_and_never_automounts(tmp_path):
    tree = tmp_path / "tree"
    (tree / "sub").mkdir(parents=True)
    for p in ("a.txt", "b.jpg", "sub/c.bin"):
        (tree / p).write_bytes(b"content")
    os.symlink("a.txt", tree / "lnk")
    os.mkfifo(tree / "fifo")  # opening a fifo would block: a strong canary
    log = tmp_path / "strace.log"
    code = (
        "import sys, os; sys.path.insert(0, %r)\n"
        "from batch_name_edit.engine import scan\n"
        "scan.scan_folder(os.fsencode(%r), scan.ScanOptions(recursive=True, include_hidden=True))\n"
        "scan.scan_items([os.fsencode(%r), os.fsencode(%r), os.fsencode(%r)])\n"
    ) % (SRC, str(tree), str(tree / "a.txt"), str(tree / "lnk"), str(tree / "fifo"))
    r = subprocess.run(["strace", "-f", "-qq", "-e", "trace=open,openat,openat2,statx,newfstatat,stat,lstat",
                        "-o", str(log), sys.executable, "-I", "-c", code],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    root = str(tree)
    opens, stats = [], []
    for line in log.read_text().splitlines():
        if re.search(r"\bopen(at2?)?\(", line):
            # path argument: absolute under tree, or relative to a tree dirfd (we only open
            # relative names from directory fds, so check the flags of every relative open too)
            m = re.search(r'open(?:at2?)?\((?:[^,]+, )?"([^"]*)", ([^,)]+)', line)
            if m and (m.group(1).startswith(root) or not m.group(1).startswith("/")):
                opens.append((m.group(1), m.group(2), line))
        elif "statx(" in line:
            stats.append(line)
    tree_opens = [o for o in opens if o[0].startswith(root) or o[0] in ("sub", "a.txt", "b.jpg", "lnk", "fifo")]
    assert tree_opens, "expected directory opens to be traced"
    for path, flags, line in tree_opens:
        assert "O_DIRECTORY" in flags and "O_NOFOLLOW" in flags, line
    tree_stats = [s for s in stats if root in s or re.search(r'"(a\.txt|b\.jpg|lnk|fifo|sub|c\.bin)"', s)]
    assert tree_stats
    for s in tree_stats:
        assert "AT_NO_AUTOMOUNT" in s and "AT_SYMLINK_NOFOLLOW" in s, s

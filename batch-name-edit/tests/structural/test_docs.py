"""Docs that must stay true: safety.md cites real tests; fs-support.md is what the generator writes."""
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def test_every_test_cited_in_safety_md_exists():
    text = (REPO / "docs" / "safety.md").read_text()
    refs = set(re.findall(r"`(tests/[\w/]+\.py)::(\w+)`", text))
    assert len(refs) > 50
    missing = []
    for path, name in sorted(refs):
        src = (REPO / path).read_text() if (REPO / path).exists() else ""
        if not re.search(rf"^(def {name}\b|{name} = )", src, re.M):
            missing.append(f"{path}::{name}")
    assert not missing, missing


def test_fs_support_md_is_generated_from_the_allowlist_and_results():
    r = subprocess.run([sys.executable, str(REPO / "tests" / "fsmatrix" / "fs_support.py"), "--check"])
    assert r.returncode == 0, "docs/fs-support.md is stale: run python3 tests/fsmatrix/fs_support.py"

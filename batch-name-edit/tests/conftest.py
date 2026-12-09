import os
import shutil
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

# Real-filesystem test roots (PLAN §6): tmpfs via $TMPDIR, the home filesystem via ~/.cache.
HOME_TEST_ROOT = Path(os.path.expanduser("~/.cache/batch-name-edit-tests"))


def _fresh_dir(base: Path) -> Path:
    base.mkdir(parents=True, exist_ok=True)
    d = base / f"t-{uuid.uuid4().hex[:12]}"
    d.mkdir()
    return d


@pytest.fixture(params=["tmpfs", "homefs"])
def realdir(request, tmp_path):
    """A fresh empty directory on tmpfs and, separately, on the home filesystem."""
    if request.param == "tmpfs":
        yield tmp_path
        return
    d = _fresh_dir(HOME_TEST_ROOT)
    try:
        yield d
    finally:
        # Test fixture cleanup of our own scratch directory (tests are not engine code).
        shutil.rmtree(d, ignore_errors=True)

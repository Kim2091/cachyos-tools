"""PLAN §6.7: 100 000-entry folder scan <= 2 s (tmpfs and the home filesystem). Not in make check."""
import os
import time

import pytest

from batch_name_edit.engine import scan

N = 100_000


@pytest.fixture
def big(realdir):
    fd = os.open(realdir, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for i in range(N):
            os.close(os.open(f"IMG_{i:06d}.jpg", os.O_CREAT | os.O_WRONLY, 0o644, dir_fd=fd))
    finally:
        os.close(fd)
    return realdir


def test_scan_100k_within_budget(big, record_property):
    t = time.perf_counter()
    snap = scan.scan_folder(os.fsencode(str(big)))
    dt = time.perf_counter() - t
    record_property("scan_seconds", dt)
    print(f"\n100k scan: {dt:.2f} s on {snap.dirs[0].volume.fstype}")
    assert len(snap.entries) == N
    assert dt <= 2.0

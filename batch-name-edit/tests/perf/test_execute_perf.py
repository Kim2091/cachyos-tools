"""PLAN §6.7: execute 100k fast steps on the home filesystem; measured and reported (target <= 60 s)."""
import os
import shutil
import tempfile
import time

from batch_name_edit.engine.executor import execute
from exec_helpers import plan_real

N = 100_000


def test_execute_100k_fast_steps_home(monkeypatch):
    base = os.path.expanduser("~/.cache/batch-name-edit-tests")
    os.makedirs(base, exist_ok=True)
    root = tempfile.mkdtemp(dir=base)
    state = tempfile.mkdtemp(dir=base)
    monkeypatch.setenv("XDG_STATE_HOME", state)
    try:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        for i in range(N):
            os.close(os.open(f"f{i:06d}", os.O_CREAT | os.O_WRONLY, 0o644, dir_fd=fd))
        os.close(fd)
        t0 = time.perf_counter()
        plan = plan_real(root, [("add", {"prefix": "x_"})])
        t1 = time.perf_counter()
        rep = execute(plan)
        t2 = time.perf_counter()
        print(f"\n100k: scan+preview+validate+plan {t1 - t0:.1f} s, execute {t2 - t1:.1f} s "
              f"({len(plan.steps)} steps, strict={sum(s.strict for s in plan.steps)})")
        assert rep.state == "complete"
        assert len(os.listdir(root)) == N and all(n.startswith("x_") for n in os.listdir(root))
        assert t2 - t1 <= 60
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(state, ignore_errors=True)

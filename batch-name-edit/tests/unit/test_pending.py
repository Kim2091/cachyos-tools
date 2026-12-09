"""Pending plan files for exec --plan (PLAN §3.3): only well-formed plans are ever run."""
import dataclasses

import pytest

from batch_name_edit.engine import pending
from batch_name_edit.engine.planner import make_plan
from exec_helpers import fake, plan_fake


@pytest.fixture(autouse=True)
def state_home(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state")))


def _with(plan, **step_changes):
    steps = [dataclasses.replace(plan.steps[0], **step_changes)] + list(plan.steps[1:])
    return make_plan(plan.batch_id, plan.kind, plan.parent_batch, plan.preview_id, plan.volumes, plan.dirs,
                     plan.items, steps, plan.uses_dir_count)


def test_round_trip():
    fs = fake(["a", "b"])
    plan = plan_fake(fs, [("add", {"prefix": "x"})])
    assert pending.read_plan(pending.write_plan(plan)).plan_hash == plan.plan_hash


@pytest.mark.parametrize("bad", [b"../a", b"sub/a", b"..", b".", b"", b"a\0b"])
def test_a_step_name_that_is_not_one_component_is_refused(bad):
    """Even with a matching hash: a rename is always relative to its folder."""
    fs = fake(["a"])
    plan = _with(plan_fake(fs, [("add", {"prefix": "x"})]), to=bad)
    with pytest.raises(pending.PlanFileError, match="invalid name"):
        pending.read_plan(pending.write_plan(plan))

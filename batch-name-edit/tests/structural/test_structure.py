import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from structural.checker import ENGINE_DIR, check_engine, check_frontend_source, check_frontends, check_source

ROOT = Path(__file__).resolve().parents[2]


def test_engine_has_no_violations():
    violations = check_engine()
    assert violations == [], "\n".join(map(str, violations))


# The checker must actually catch things (PLAN M0 acceptance: "demonstrably fail").
@pytest.mark.parametrize(
    "module, src, rule",
    [
        ("scan.py", "import os\nos.unlink(b'x')", "banned-call"),
        ("scan.py", "import os\nos.remove('x')", "banned-call"),
        ("scan.py", "from pathlib import Path\nPath('x').unlink()", "banned-call"),
        ("scan.py", "import shutil\nshutil.rmtree('x')", "forbidden-import"),
        ("scan.py", "import os\nos.rename('a', 'b')", "kernel-rename"),
        ("scan.py", "import os\nos.replace('a', 'b')", "kernel-rename"),
        ("presets.py", "import os\nos.replace('a', 'b')", "kernel-rename"),
        ("settings.py", "import os\nos.rename('a', 'b')", "kernel-rename"),
        ("settings.py", "import os\nos.unlink('a')", "banned-call"),
        ("planner.py", "from . import sysops\nsysops.rename_noreplace(3, b'a', b'b')", "primitive-caller"),
        ("scan.py", "open('x', 'w')", "write-outside-writer"),
        ("scan.py", "open('x', mode='a')", "write-outside-writer"),
        ("scan.py", "import os\nos.open('x', os.O_WRONLY | os.O_CREAT)", "write-outside-writer"),
        ("scan.py", "import os\nfd = os.open(b'd', os.O_PATH)", "banned-name"),
        ("sysops.py", "_renameat2(1, b'a', 1, b'b', 0)", "renameat2-flag"),
        ("sysops.py", "RENAME_EXCHANGE = 2", "banned-name"),
        ("scan.py", "import PySide6", "forbidden-import"),
        ("scan.py", "from batch_name_edit.gui import x", "forbidden-import"),
        ("scan.py", "from pathlib import Path\nPath('x').write_text('y')", "write-outside-writer"),
    ],
)
def test_checker_catches_forbidden_code(module, src, rule):
    rules = {v.rule for v in check_source(module, src)}
    assert rule in rules, rules


def test_writer_modules_may_write_but_never_delete():
    src = "import os\nos.open('j', os.O_WRONLY | os.O_CREAT | os.O_EXCL)\nos.fsync(3)"
    assert check_source("journal.py", src) == []
    assert any(v.rule == "banned-call" for v in check_source("journal.py", "import os\nos.unlink('j')"))


def test_only_history_may_unlink_and_only_via_os_unlink():
    """Retention deletes our own journal files (PLAN §5.15); nothing else in the engine deletes."""
    assert check_source("history.py", "import os\nos.unlink(b'j')") == []
    assert any(v.rule == "banned-call" for v in check_source("history.py", "import os\nos.unlinkat(3, b'j')"))
    assert any(v.rule == "banned-call" for v in check_source("history.py", "from pathlib import Path\nPath('j').unlink()"))
    assert any(v.rule == "banned-call" for v in check_source("history.py", "import os\nos.rmdir(b'j')"))
    assert any(v.rule == "banned-call" for v in check_source("recovery.py", "import os\nos.unlink(b'j')"))


def test_executor_may_call_primitive():
    assert check_source("executor.py", "from . import sysops\nsysops.rename_noreplace(3, b'a', b'b')") == []


def test_engine_imports_without_qt():
    code = textwrap.dedent(
        """
        import sys, importlib, pkgutil
        class Block:
            def find_spec(self, name, path=None, target=None):
                if name.split('.')[0] in ('PySide6', 'shiboken6', 'PyQt5', 'PyQt6'):
                    raise ImportError('blocked ' + name)
                return None
        sys.meta_path.insert(0, Block())
        import batch_name_edit.engine as eng
        for m in pkgutil.walk_packages(eng.__path__, 'batch_name_edit.engine.'):
            importlib.import_module(m.name)
        print('ok')
        """
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       env={"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin"})
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stderr


def test_engine_dir_exists():
    assert (ENGINE_DIR / "sysops.py").is_file()


def test_every_allowlist_entry_cites_committed_evidence():
    from batch_name_edit.engine.fs_allowlist import ALLOWLIST
    assert ALLOWLIST, "allowlist must not be empty"
    for fstype, e in ALLOWLIST.items():
        assert e.fstype == fstype
        assert e.evidence, f"{fstype}: no evidence"
        for rel in e.evidence:
            assert (ROOT / rel).is_file(), f"{fstype}: missing evidence file {rel}"
        assert e.identity in ("STRONG", "WEAK")
        assert e.name_rules in ("POSIX", "WINDOWS")
        assert e.default_case_rule in ("SENSITIVE", "INSENSITIVE", "UNKNOWN")


def test_refused_types_are_not_allowlisted():
    from batch_name_edit.engine.fs_allowlist import ALLOWLIST, REFUSAL_REASONS
    assert not set(ALLOWLIST) & set(REFUSAL_REASONS)
    assert "msdos" not in ALLOWLIST and not any(t.startswith("fuse") for t in ALLOWLIST)


def test_front_ends_change_files_only_through_the_engine():
    violations = check_frontends()
    assert violations == [], "\n".join(map(str, violations))


@pytest.mark.parametrize("src", [
    "import os\nos.rename(a, b)",
    "import shutil\nshutil.move(a, b)",
    "import os\nos.unlink(p)",
    "from pathlib import Path\nPath(p).unlink()",
    "p.write_text('x')",
    "import os\nos.open(p, os.O_WRONLY | os.O_CREAT)",
    "open(p, 'w')",
    "from batch_name_edit.engine import sysops",
    "from batch_name_edit.engine.executor import execute",
    "sysops.rename_noreplace(1, a, b)",
])
def test_frontend_checker_catches_file_changes(src):
    assert check_frontend_source("gui/x.py", src)


def test_frontend_checker_allows_ordinary_code():
    assert check_frontend_source("gui/x.py", "import os, shutil\nshutil.which('x')\ns.replace('a', 'b')\n"
                                              "os.open(p, os.O_RDONLY)\nopen(p)\nopen(p, 'rb')") == []


def test_settings_may_replace_only_its_own_file():
    assert check_source("settings.py", "import os\nos.replace(t, p)") == []

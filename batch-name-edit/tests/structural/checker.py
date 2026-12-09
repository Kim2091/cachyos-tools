"""Static rules for src/batch_name_edit/engine (PLAN §3.1, §5.3, §5.8).

Each rule is a cheap AST check. ``check_source`` is pure so tests can show that a forbidden
call is actually caught.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

ENGINE_DIR = Path(__file__).resolve().parents[2] / "src" / "batch_name_edit" / "engine"
PKG_DIR = ENGINE_DIR.parent
FRONTENDS = ("cli", "gui")

# Modules that may write files, and only below the app's own XDG directories (runtime-asserted).
WRITERS = {"journal.py", "presets.py", "locks.py", "settings.py", "history.py", "pending.py"}
# The only module that may hold a kernel rename; the only callers of its primitive.
PRIMITIVE_MODULE = "sysops.py"
PRIMITIVE_CALLERS = {"executor.py"}

# Never allowed anywhere in the engine.
BANNED_CALLS = {
    "unlink", "unlinkat", "rmdir", "removedirs", "rmtree", "ftruncate", "renames",
    "copyfile", "copy2", "copytree", "mknod", "mkfifo", "setxattr", "removexattr",
    "lchown", "chown", "chmod", "lchmod", "fchmod", "fchown", "utime", "symlink",
    "symlink_to", "hardlink_to", "link_to",
}
# The only exceptions to BANNED_CALLS: retention deletes our own journal files (PLAN §5.15), and
# exec deletes the pending plan file it was handed (§3.3). Both assert the path at run time.
UNLINK_ALLOWED = {"history.py": {"unlink"}, "pending.py": {"unlink"}}
# The only exception to "no kernel rename outside sysops": the settings file is saved atomically
# (temp file, then os.replace over settings.json), both names fixed and asserted at run time.
REPLACE_ALLOWED = {"settings.py"}
# Names that are also ordinary methods (list.remove, str.replace...): banned as os.<name>.
BANNED_OS_CALLS = {"remove", "truncate", "link", "replace", "rename"}
# Only in WRITERS.
WRITER_ONLY_CALLS = {"write_text", "write_bytes", "touch", "mkdir", "makedirs", "fsync",
                     "fdatasync", "fallocate_keep_size"}
BANNED_NAMES = {"O_PATH", "RENAME_EXCHANGE", "RENAME_WHITEOUT", "shutil"}
KERNEL_RENAME_NAMES = {"rename", "renameat", "renameat2", "_renameat2", "replace"}
WRITE_OPEN_FLAGS = {"O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND", "O_TMPFILE"}
FORBIDDEN_IMPORT_ROOTS = {"PySide6", "PyQt5", "PyQt6", "shiboken6", "shutil"}
FORBIDDEN_IMPORT_PREFIXES = ("batch_name_edit.cli", "batch_name_edit.gui")


@dataclass(frozen=True)
class Violation:
    module: str
    line: int
    rule: str
    detail: str

    def __str__(self) -> str:
        return f"{self.module}:{self.line}: {self.rule}: {self.detail}"


def _call_name(node: ast.Call) -> tuple[str | None, str | None]:
    """(object name, attribute or function name) for simple calls."""
    f = node.func
    if isinstance(f, ast.Name):
        return None, f.id
    if isinstance(f, ast.Attribute):
        base = f.value
        obj = base.id if isinstance(base, ast.Name) else None
        return obj, f.attr
    return None, None


def _names_in(node: ast.AST) -> set[str]:
    out = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Name):
            out.add(n.id)
        elif isinstance(n, ast.Attribute):
            out.add(n.attr)
    return out


def check_source(module: str, source: str) -> list[Violation]:
    """Check one engine module. ``module`` is its file name relative to engine/."""
    tree = ast.parse(source, filename=module)
    base = Path(module).name
    is_writer = base in WRITERS
    v: list[Violation] = []

    def add(node, rule, detail):
        v.append(Violation(module, getattr(node, "lineno", 0), rule, detail))

    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for name in names:
                root = name.split(".")[0]
                if root in FORBIDDEN_IMPORT_ROOTS or name.startswith(FORBIDDEN_IMPORT_PREFIXES):
                    add(node, "forbidden-import", name)
            if isinstance(node, ast.ImportFrom) and node.module == "os":
                for a in node.names:
                    if a.name in BANNED_CALLS | KERNEL_RENAME_NAMES:
                        add(node, "forbidden-import", f"from os import {a.name}")

        if isinstance(node, ast.Name) and node.id in BANNED_NAMES:
            add(node, "banned-name", node.id)
        if isinstance(node, ast.Attribute) and node.attr in BANNED_NAMES:
            add(node, "banned-name", node.attr)

        if isinstance(node, ast.Call):
            obj, name = _call_name(node)
            allowed = obj == "os" and name in UNLINK_ALLOWED.get(base, set())
            if (name in BANNED_CALLS and not allowed) or (obj == "os" and name in BANNED_OS_CALLS - {"replace", "rename"}):
                add(node, "banned-call", f"{obj + '.' if obj else ''}{name}")
            sync_ok = base == PRIMITIVE_MODULE and name in ("fsync", "fdatasync")
            if name in WRITER_ONLY_CALLS and not is_writer and not sync_ok:
                add(node, "write-outside-writer", f"{obj + '.' if obj else ''}{name}")
            if obj == "os" and name in KERNEL_RENAME_NAMES and not (name == "replace" and base in REPLACE_ALLOWED):
                add(node, "kernel-rename", f"os.{name}")
            if name in ("_renameat2", "renameat2") and base != PRIMITIVE_MODULE:
                add(node, "kernel-rename", name)
            if name == "rename_noreplace" and base not in PRIMITIVE_CALLERS | {PRIMITIVE_MODULE}:
                add(node, "primitive-caller", f"rename_noreplace called from {base}")
            if name == "_renameat2" and base == PRIMITIVE_MODULE:
                if len(node.args) != 5 or not (
                    isinstance(node.args[4], ast.Name) and node.args[4].id == "RENAME_NOREPLACE"
                ):
                    add(node, "renameat2-flag", "renameat2 must be passed RENAME_NOREPLACE only")
            # Writing opens.
            if name == "open" and obj in (None, "io", "builtins"):
                mode = None
                if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                    mode = node.args[1].value
                for kw in node.keywords:
                    if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                        mode = kw.value.value
                if mode is not None and isinstance(mode, str) and set(mode) & set("wax+"):
                    if not is_writer:
                        add(node, "write-outside-writer", f"open(..., {mode!r})")
                elif mode is not None and not isinstance(mode, str):
                    add(node, "write-outside-writer", "open() with non-literal mode")
                elif len(node.args) >= 2 and not isinstance(node.args[1], ast.Constant):
                    add(node, "write-outside-writer", "open() with non-literal mode")
            if obj == "os" and name == "open":
                flags = _names_in(node.args[1]) if len(node.args) >= 2 else set()
                for kw in node.keywords:
                    if kw.arg == "flags":
                        flags |= _names_in(kw.value)
                if flags & WRITE_OPEN_FLAGS and not is_writer:
                    add(node, "write-outside-writer", f"os.open with {sorted(flags & WRITE_OPEN_FLAGS)}")
    return v


def check_engine(engine_dir: Path = ENGINE_DIR) -> list[Violation]:
    out: list[Violation] = []
    for p in sorted(engine_dir.rglob("*.py")):
        rel = str(p.relative_to(engine_dir))
        out.extend(check_source(rel, p.read_text(encoding="utf-8")))
    return out


# --- front ends (cli/, gui/): every file change goes through engine.api (PLAN §3.1) ------------
FRONTEND_FS_MODULES = {"os", "shutil", "sysops", "pathlib", "Path"}
FRONTEND_BANNED = {"rename", "renames", "replace", "unlink", "unlinkat", "remove", "rmdir", "removedirs", "rmtree",
                   "move", "copy", "copy2", "copyfile", "copytree", "link", "symlink", "truncate", "ftruncate",
                   "chmod", "chown", "utime", "mkdir", "makedirs", "write_text", "write_bytes", "touch"}
FRONTEND_ANYWHERE = {"renameat2", "_renameat2", "rename_noreplace", "rmtree", "write_text", "write_bytes",
                     "unlink", "rmdir", "symlink_to", "hardlink_to"}
FRONTEND_ENGINE_IMPORTS = {"batch_name_edit.engine.sysops", "batch_name_edit.engine.executor",
                           "batch_name_edit.engine.journal"}


def check_frontend_source(module: str, source: str) -> list[Violation]:
    """A front end may read files and run helper programs, but never rename, delete or write one,
    and never reach past engine.api to the executor, journal or kernel primitive."""
    v: list[Violation] = []
    for node in ast.walk(ast.parse(source, module)):
        if isinstance(node, ast.Call):
            obj, name = _call_name(node)
            if (obj in FRONTEND_FS_MODULES and name in FRONTEND_BANNED) or name in FRONTEND_ANYWHERE:
                v.append(Violation(module, node.lineno, "frontend-file-change", f"{obj + '.' if obj else ''}{name}"))
            if obj == "os" and name == "open":
                flags = set()
                for a in node.args[1:2]:
                    flags |= _names_in(a)
                for kw in node.keywords:
                    if kw.arg == "flags":
                        flags |= _names_in(kw.value)
                if flags & WRITE_OPEN_FLAGS:
                    v.append(Violation(module, node.lineno, "frontend-file-change", "os.open for writing"))
            if name == "open" and obj in (None, "io", "builtins"):
                mode = node.args[1].value if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) else None
                for kw in node.keywords:
                    if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                        mode = kw.value.value
                if not isinstance(mode, str) and (len(node.args) >= 2 or any(k.arg == "mode" for k in node.keywords)):
                    v.append(Violation(module, node.lineno, "frontend-file-change", "open() with non-literal mode"))
                elif isinstance(mode, str) and set(mode) & set("wax+"):
                    v.append(Violation(module, node.lineno, "frontend-file-change", f"open(..., {mode!r})"))
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                   [node.module or ""] + [f"{node.module}.{a.name}" for a in node.names]
            for m in mods:
                if m in FRONTEND_ENGINE_IMPORTS:
                    v.append(Violation(module, node.lineno, "frontend-engine-internals", m))
    return v


def check_frontends(pkg_dir: Path = PKG_DIR) -> list[Violation]:
    out: list[Violation] = []
    for fe in FRONTENDS:
        for p in sorted((pkg_dir / fe).rglob("*.py")) if (pkg_dir / fe).is_dir() else ():
            out.extend(check_frontend_source(f"{fe}/{p.relative_to(pkg_dir / fe)}", p.read_text(encoding="utf-8")))
    return out

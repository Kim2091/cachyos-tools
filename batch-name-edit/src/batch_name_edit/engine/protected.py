"""Protected paths (PLAN §5.12). Applied to an item's canonical path and to its path after rename."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

APP = b"batch-name-edit"
SYSTEM_TOP = (b"/usr", b"/etc", b"/boot", b"/bin", b"/sbin", b"/lib", b"/lib64", b"/var",
              b"/proc", b"/sys", b"/dev", b"/opt", b"/root", b"/srv")
VCS_DIRS = (b".git", b".hg", b".svn")


@dataclass(frozen=True)
class Protection:
    severity: str        # "ERROR" | "ACK"
    code: str
    message: str
    overridable: bool    # by CLI --allow-protected (never for the app's own directories)


def _xdg(var: str, default: str) -> bytes:
    v = os.environ.get(var)
    return os.fsencode(v if v and os.path.isabs(v) else os.path.expanduser(default))


def app_dirs() -> tuple[bytes, ...]:
    return (
        os.path.join(_xdg("XDG_STATE_HOME", "~/.local/state"), APP),
        os.path.join(_xdg("XDG_CONFIG_HOME", "~/.config"), APP),
        os.path.join(_xdg("XDG_DATA_HOME", "~/.local/share"), APP),
        os.path.join(_xdg("XDG_CACHE_HOME", "~/.cache"), APP),
    )


_USER_DIR_LINE = re.compile(rb'^XDG_[A-Z]+_DIR="(.*)"\s*$')


def xdg_user_dirs(home: bytes) -> tuple[bytes, ...]:
    """~/Documents etc. from user-dirs.dirs (read only)."""
    cfg = os.path.join(_xdg("XDG_CONFIG_HOME", "~/.config"), b"user-dirs.dirs")
    out = []
    try:
        with open(cfg, "rb") as f:
            for line in f:
                m = _USER_DIR_LINE.match(line.strip())
                if m:
                    p = m.group(1).replace(b"$HOME", home)
                    if p.rstrip(b"/") != home.rstrip(b"/"):
                        out.append(os.path.normpath(p))
    except OSError:
        pass
    return tuple(out)


def _inside_or_equal(path: bytes, root: bytes) -> bool:
    root = root.rstrip(b"/") or b"/"
    return path == root or path.startswith(root + b"/")


class ProtectedPaths:
    def __init__(self, home: bytes | None = None, user: bytes | None = None,
                 extra: tuple[bytes, ...] = (), app: tuple[bytes, ...] | None = None):
        self.home = os.path.normpath(home if home is not None else os.fsencode(os.path.expanduser("~")))
        self.user = user if user is not None else os.fsencode(os.environ.get("USER", "") or str(os.getuid()))
        self.app = tuple(os.path.normpath(p) for p in (app if app is not None else app_dirs()))
        self.user_dirs = xdg_user_dirs(self.home)
        self.extra = tuple(os.path.normpath(p) for p in extra)
        # Every path some rule names exactly (an equality, a root of an "inside" rule, or an
        # ancestor of an app folder). Their parents are the folders where a child name alone
        # can make a difference; see check_in_dir.
        special = set(self.app) | set(SYSTEM_TOP) | {b"/run"} | set(self.user_dirs) | set(self.extra)
        special |= {d.rstrip(b"/") for d in (b"/home", self.home, b"/mnt", b"/media", b"/run/media",
                                              b"/run/media/" + self.user)}
        for a in self.app:
            x = a
            while x not in (b"/", b""):
                special.add(x)
                x = os.path.dirname(x)
        self._special_parents = {os.path.dirname(x) for x in special}
        self._dir_clear: dict[tuple[bytes, bool], bool] = {}

    def check(self, path: bytes, is_dir: bool | None = None) -> list[Protection]:
        """All protections that apply to one absolute path (bytes).

        ``is_dir`` is the item's kind; pass it when checking a path the item will only have
        after the rename (nothing exists there yet). None means: look at the disk.
        """
        p = os.path.normpath(path)
        out: list[Protection] = []

        for a in self.app:
            if _inside_or_equal(p, a):
                return [Protection("ERROR", "PROTECTED_APP_STATE",
                                   "this is Batch Name Edit's own state, settings or history", False)]

        if p == b"/":
            out.append(Protection("ERROR", "PROTECTED_SYSTEM", "the root folder", True))
        for top in SYSTEM_TOP:
            if _inside_or_equal(p, top):
                out.append(Protection("ERROR", "PROTECTED_SYSTEM", f"system folder {os.fsdecode(top)}", True))
        if _inside_or_equal(p, b"/run"):
            media_user = b"/run/media/" + self.user
            if not (p.startswith(media_user + b"/") and p.count(b"/") >= 5):
                out.append(Protection("ERROR", "PROTECTED_SYSTEM", "system folder /run", True))

        for d in (b"/home", self.home, b"/mnt", b"/media", b"/run/media", b"/run/media/" + self.user):
            if p == d.rstrip(b"/"):
                out.append(Protection("ERROR", "PROTECTED_TOPLEVEL",
                                      f"{os.fsdecode(d)} itself (its contents are fine)", True))

        if p.startswith(self.home + b"/"):
            first = p[len(self.home) + 1:].split(b"/", 1)
            if first[0].startswith(b"."):
                if len(first) > 1 or (is_dir if is_dir is not None else self._is_dir(p)):
                    out.append(Protection("ERROR", "PROTECTED_HOME_DOTDIR",
                                          "a hidden folder in your home folder, or something inside one", True))
                else:
                    out.append(Protection("ACK", "HOME_DOTFILE", "a hidden settings file in your home folder", False))

        parts = p.split(b"/")
        if any(seg in VCS_DIRS for seg in parts):
            out.append(Protection("ERROR", "PROTECTED_VCS", "a version-control folder (.git) or something inside one", True))

        for ud in self.user_dirs:
            if p == ud:
                out.append(Protection("ACK", "XDG_USER_DIR", f"your {os.path.basename(os.fsdecode(ud))} folder itself", False))

        for e in self.extra:
            if _inside_or_equal(p, e):
                out.append(Protection("ERROR", "PROTECTED_USER_LIST", "listed as protected in settings", True))
        if any(_inside_or_equal(a, p) for a in self.app):     # renaming a parent moves the app's state too
            out.append(Protection("ERROR", "PROTECTED_APP_STATE_PARENT",
                                  "contains Batch Name Edit's own state, settings or history", False))
        return out

    def check_in_dir(self, folder: bytes, name: bytes, is_dir: bool) -> list[Protection]:
        """``check(join(folder, name), is_dir)``, fast for the common case (PLAN §6.7).

        A child of a folder that ``check`` finds clear can only be protected if the folder is the
        home folder, the name is a version-control folder, or the child is one of the paths a
        rule names exactly (then the folder is in ``_special_parents``). Every other case, and
        anything unusual about the input, takes the full check. Equality with ``check`` is a
        property test (tests/unit/test_protected.py).
        """
        if (not folder.startswith(b"/") or folder == b"/" or folder != os.path.normpath(folder)
                or not name or b"/" in name or name in (b".", b"..") or name in VCS_DIRS
                or folder == self.home or folder in self._special_parents):
            return self.check(os.path.join(folder, name), is_dir=is_dir)
        clear = self._dir_clear.get((folder, True))
        if clear is None:
            clear = not self.check(folder, is_dir=True)
            self._dir_clear[(folder, True)] = clear
        if clear:
            return []
        return self.check(os.path.join(folder, name), is_dir=is_dir)

    @staticmethod
    def _is_dir(p: bytes) -> bool:
        try:
            st = os.lstat(p)
        except OSError:
            return False
        return (st.st_mode & 0o170000) == 0o040000

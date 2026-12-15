#!/usr/bin/env python3
"""Boxkeeper: a small GUI for managing distrobox boxes.

Each box is an Arch Linux container with its own home folder under ~/boxes/<name>.
Deleting a box removes the container, its app-menu entries, any image left over
from duplicating it, and (if you choose) its home folder.
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk, Pango  # noqa: E402

APP_ID = "io.boxkeeper.Boxkeeper"
HOST_HOME = os.path.realpath(os.path.expanduser("~"))
BOXES_DIR = os.path.join(HOST_HOME, "boxes")
DEFAULT_IMAGE = "docker.io/library/archlinux:latest"
APPS_DIR = os.path.join(GLib.get_user_data_dir(), "applications")
NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")

# Lists the GUI apps installed inside a box: path <TAB> name <TAB> hidden <TAB> type
LIST_APPS_SH = r"""
for f in /usr/share/applications/*.desktop; do
  [ -e "$f" ] || continue
  n=$(grep -m1 '^Name=' "$f" | cut -d= -f2-)
  t=$(grep -m1 '^Type=' "$f" | cut -d= -f2-)
  h=$(grep -m1 -iE '^(NoDisplay|Hidden)=true' "$f")
  printf '%s\t%s\t%s\t%s\n' "$f" "$n" "${h:+1}" "$t"
done
"""


# --------------------------------------------------------------------------- #
# Talking to podman / distrobox
# --------------------------------------------------------------------------- #

def run_quiet(argv):
    """Run a command and return its stdout; raise RuntimeError on failure."""
    p = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip() or f"{argv[0]} failed")
    return p.stdout


def in_box(name, argv):
    return ["distrobox", "enter", name, "--", *argv]


class Box:
    def __init__(self, data):
        self.name = data["Name"].lstrip("/")
        self.state = data.get("State", {}).get("Status", "unknown")
        self.image = data.get("ImageName", "")
        self.image_id = data.get("Image", "")
        env = dict(e.split("=", 1) for e in (data.get("Config", {}).get("Env") or []) if "=" in e)
        self.home = env.get("HOME", HOST_HOME)
        self.own_network = data.get("HostConfig", {}).get("NetworkMode", "host") != "host"

    @property
    def vpn_dir(self):
        return os.path.join(self.home, ".config", "boxvpn")

    @property
    def has_vpn(self):
        """Set up with boxvpn: WireGuard configs live in <home>/.config/boxvpn."""
        return not self.shares_home and os.path.isdir(self.vpn_dir)

    def vpn_servers(self):
        try:
            return sorted(f[:-5] for f in os.listdir(self.vpn_dir) if f.endswith(".conf"))
        except OSError:
            return []

    def vpn_current(self):
        try:
            with open(os.path.join(self.vpn_dir, ".current")) as f:
                return f.read().strip()
        except OSError:
            return ""

    @property
    def vpn_autoconnect(self):
        return not os.path.exists(os.path.join(self.vpn_dir, ".no-autoconnect"))

    @property
    def running(self):
        return self.state == "running"

    @property
    def shares_home(self):
        return os.path.realpath(self.home) == HOST_HOME

    @property
    def is_clone_image(self):
        return self.image.startswith("localhost/")


def list_boxes():
    names = run_quiet(["podman", "ps", "-a", "--filter", "label=manager=distrobox",
                       "--format", "{{.Names}}"]).split()
    if not names:
        return []
    data = json.loads(run_quiet(["podman", "container", "inspect", *names]))
    return sorted((Box(d) for d in data), key=lambda b: b.name.lower())


def snapshot():
    """A cheap fingerprint of the current state, used to notice outside changes."""
    try:
        out = run_quiet(["podman", "ps", "-a", "--filter", "label=manager=distrobox",
                         "--format", "{{.Names}} {{.State}}"])
    except Exception as e:  # noqa: BLE001
        out = str(e)
    try:
        mtime = os.stat(APPS_DIR).st_mtime_ns
    except OSError:
        mtime = 0
    return (out, mtime)


class ExportedApp:
    def __init__(self, path, info, source):
        self.path = path
        self.info = info
        self.source = source  # desktop file name inside the box, e.g. "gimp.desktop"


def exported_apps(box_name):
    """Launchers distrobox-export put in the host's app menu for this box."""
    apps = []
    prefix = box_name + "-"
    try:
        files = sorted(os.listdir(APPS_DIR))
    except OSError:
        return apps
    for fn in files:
        if not (fn.startswith(prefix) and fn.endswith(".desktop")):
            continue
        path = os.path.join(APPS_DIR, fn)
        kf = GLib.KeyFile()
        try:
            kf.load_from_file(path, GLib.KeyFileFlags.NONE)
            argv = shlex.split(kf.get_string("Desktop Entry", "Exec"))
        except (GLib.Error, ValueError):
            continue
        # Box names can be prefixes of each other ("foo" vs "foo-bar"), so check
        # that the launcher actually enters *this* box.
        if "-n" not in argv or "--" not in argv:
            continue
        i = argv.index("-n")
        if i + 1 >= len(argv) or argv[i + 1] != box_name:
            continue
        info = Gio.DesktopAppInfo.new_from_filename(path)
        if info is None:
            continue
        apps.append(ExportedApp(path, info, fn[len(prefix):]))
    return apps


def app_display_name(app, box_name):
    name = app.info.get_name() or app.source
    return name.removesuffix(f" (on {box_name})")


def list_box_apps(box_name):
    """[(path_in_box, name)] for the visible GUI apps installed in the box."""
    out = run_quiet(in_box(box_name, ["sh", "-c", LIST_APPS_SH]))
    apps = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) != 4:
            continue
        path, name, hidden, typ = parts
        if hidden or typ != "Application":
            continue
        apps.append((path, name or os.path.basename(path)))
    return sorted(apps, key=lambda a: a[1].lower())


def search_packages(box_name, query):
    out = run_quiet(in_box(box_name, ["pacman", "-Ss", query]))
    results, cur = [], None
    for line in out.splitlines():
        if line.startswith("    ") and cur:
            cur["desc"] = line.strip()
        elif "/" in line:
            repo_name, _, rest = line.partition(" ")
            repo, _, name = repo_name.partition("/")
            cur = {"name": name, "repo": repo, "version": rest.split(" ")[0],
                   "installed": "[installed" in rest, "desc": ""}
            results.append(cur)
    q = query.lower()
    results.sort(key=lambda r: (r["name"] != q, not r["name"].startswith(q), r["name"]))
    return results[:60]


def safe_to_delete(path):
    """Refuse to delete the host home, anything above it, or very shallow paths."""
    rp = os.path.realpath(path)
    if not os.path.isdir(rp) or rp == HOST_HOME:
        return False
    if (HOST_HOME + "/").startswith(rp.rstrip("/") + "/"):
        return False
    return rp.count("/") >= 3


def find_terminal(cmd):
    for exe, argv in (
        ("konsole", ["konsole", "-e", *cmd]),
        ("kgx", ["kgx", "--", *cmd]),
        ("gnome-terminal", ["gnome-terminal", "--", *cmd]),
        ("kitty", ["kitty", *cmd]),
        ("alacritty", ["alacritty", "-e", *cmd]),
        ("wezterm", ["wezterm", "start", "--", *cmd]),
        ("foot", ["foot", *cmd]),
        ("xterm", ["xterm", "-e", *cmd]),
    ):
        if shutil.which(exe):
            return argv
    return None


def tilde(path):
    """Show paths in your home folder as ~/..., like a file manager does."""
    if path == HOST_HOME or path.startswith(HOST_HOME + "/"):
        return "~" + path[len(HOST_HOME):]
    return path


def host_button_layout():
    """Your title-bar button layout (e.g. "icon:minimize,maximize,close"), or None."""
    src = Gio.SettingsSchemaSource.get_default()
    if src and src.lookup("org.gnome.desktop.wm.preferences", True):
        layout = Gio.Settings.new("org.gnome.desktop.wm.preferences").get_string("button-layout")
        if layout:
            return layout
    try:
        with open(os.path.join(HOST_HOME, ".config/gtk-3.0/settings.ini")) as f:
            for line in f:
                key, _, value = line.partition("=")
                if key.strip() == "gtk-decoration-layout" and value.strip():
                    return value.strip()
    except OSError:
        pass
    return None


def copy_button_layout(home):
    """Give a box's home folder your title-bar buttons.

    GTK apps that draw their own title bar (Firefox, LibreWolf, GNOME apps) read
    the layout from dconf, and a box with its own home has an empty dconf, so
    they'd show only a close button. Inside a box, `gsettings set` would write
    to your own dconf (the box shares your session bus), so this writes the
    box's dconf database file directly, plus GTK's settings.ini as a fallback.
    Nothing a box already has is overwritten.
    """
    layout = host_button_layout()
    if not layout:
        return
    for ver in ("gtk-3.0", "gtk-4.0"):
        ini = os.path.join(home, ".config", ver, "settings.ini")
        if not os.path.exists(ini):
            os.makedirs(os.path.dirname(ini), exist_ok=True)
            with open(ini, "w") as f:
                f.write(f"[Settings]\ngtk-decoration-layout={layout}\n")
    db = os.path.join(home, ".config", "dconf", "user")
    if os.path.exists(db) or not shutil.which("dconf"):
        return
    keys = GLib.Dir.make_tmp("boxkeeper-XXXXXX")
    try:
        value = GLib.Variant("s", layout).print_(False)
        with open(os.path.join(keys, "00-buttons"), "w") as f:
            f.write(f"[org/gnome/desktop/wm/preferences]\nbutton-layout={value}\n")
        os.makedirs(os.path.dirname(db), exist_ok=True)
        subprocess.run(["dconf", "compile", db, keys], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    finally:
        shutil.rmtree(keys, ignore_errors=True)


def human_size(n):
    return GLib.format_size(n) if n else "0 bytes"


def dir_size(path):
    p = subprocess.run(["du", "-sb", path], capture_output=True, text=True)
    try:
        return int(p.stdout.split()[0])
    except (IndexError, ValueError):
        return 0


def unique_name(base, taken):
    if base not in taken and not os.path.exists(os.path.join(BOXES_DIR, base)):
        return base
    n = 2
    while f"{base}-{n}" in taken or os.path.exists(os.path.join(BOXES_DIR, f"{base}-{n}")):
        n += 1
    return f"{base}-{n}"


def in_background(func, done):
    """Run func() on a thread, then done(result, error) on the GTK main loop."""
    def worker():
        try:
            res, err = func(), None
        except Exception as e:  # noqa: BLE001
            res, err = None, e
        GLib.idle_add(lambda: (done(res, err), False)[1])
    threading.Thread(target=worker, daemon=True).start()


# --------------------------------------------------------------------------- #
# Long-running jobs with a progress dialog
# --------------------------------------------------------------------------- #

class JobFailed(Exception):
    pass


class Job:
    """Handed to job functions; runs commands and reports progress to the dialog."""

    def __init__(self, dialog):
        self._dialog = dialog

    def step(self, text):
        GLib.idle_add(self._dialog.set_step, text)
        self.log(f"\n▸ {text}")

    def log(self, text):
        GLib.idle_add(self._dialog.append_log, text)

    def run(self, argv, check=True):
        self.log("$ " + shlex.join(argv))
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT)
        last = ""
        for raw in iter(proc.stdout.readline, b""):
            line = ANSI_RE.sub("", raw.decode(errors="replace")).rstrip("\n").split("\r")[-1]
            if line.strip():
                last = line.strip()
                self.log(line)
        rc = proc.wait()
        if check and rc != 0:
            raise JobFailed(last or f"{argv[0]} exited with code {rc}")
        return rc


class ProgressDialog(Adw.Dialog):
    def __init__(self, title):
        super().__init__(title=title, content_width=560, can_close=False)
        tv = Adw.ToolbarView()
        self._header = Adw.HeaderBar(show_end_title_buttons=False)
        tv.add_top_bar(self._header)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      margin_top=12, margin_bottom=18, margin_start=18, margin_end=18)
        top = Gtk.Box(spacing=12)
        self._spinner = Adw.Spinner(width_request=24, height_request=24)
        self._icon = Gtk.Image(pixel_size=24, visible=False)
        self._status = Gtk.Label(label="Starting…", xalign=0, wrap=True, hexpand=True,
                                 css_classes=["heading"])
        top.append(self._spinner)
        top.append(self._icon)
        top.append(self._status)
        box.append(top)

        self._buffer = Gtk.TextBuffer()
        view = Gtk.TextView(buffer=self._buffer, editable=False, monospace=True,
                            wrap_mode=Gtk.WrapMode.WORD_CHAR, cursor_visible=False,
                            top_margin=8, bottom_margin=8, left_margin=8, right_margin=8)
        self._scroll = Gtk.ScrolledWindow(child=view, min_content_height=260,
                                          css_classes=["card"])
        self._expander = Gtk.Expander(label="Show details", child=self._scroll)
        box.append(self._expander)

        self._close = Gtk.Button(label="Close", halign=Gtk.Align.END, sensitive=False,
                                 css_classes=["pill"])
        self._close.connect("clicked", lambda *_: self.close())
        box.append(self._close)

        tv.set_content(box)
        self.set_child(tv)

    def set_step(self, text):
        self._status.set_label(text)

    def append_log(self, text):
        end = self._buffer.get_end_iter()
        self._buffer.insert(end, text + "\n")
        adj = self._scroll.get_vadjustment()
        GLib.idle_add(lambda: adj.set_value(adj.get_upper()))

    def finish(self, error):
        self._spinner.set_visible(False)
        self._icon.set_visible(True)
        self.set_can_close(True)
        self._header.set_show_end_title_buttons(True)
        self._close.set_sensitive(True)
        if error:
            self._icon.set_from_icon_name("dialog-error-symbolic")
            self._icon.add_css_class("error")
            self._status.set_label(f"Something went wrong: {error}")
            self._expander.set_expanded(True)
        else:
            self._icon.set_from_icon_name("object-select-symbolic")
            self._icon.add_css_class("success")
            self._status.set_label("Done")


# --------------------------------------------------------------------------- #
# Dialogs
# --------------------------------------------------------------------------- #

def form_dialog(title, action_label, page, on_action):
    """A dialog with Cancel / <action> in the header and a preferences page body."""
    dlg = Adw.Dialog(title=title, content_width=520)
    tv = Adw.ToolbarView()
    hb = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
    cancel = Gtk.Button(label="Cancel")
    cancel.connect("clicked", lambda *_: dlg.close())
    action = Gtk.Button(label=action_label, css_classes=["suggested-action"])
    action.connect("clicked", lambda *_: on_action())
    hb.pack_start(cancel)
    hb.pack_end(action)
    tv.add_top_bar(hb)
    tv.set_content(page)
    dlg.set_child(tv)
    dlg.action_button = action
    return dlg


def parse_packages(text):
    return [p for p in re.split(r"[\s,]+", text.strip()) if p]


def _host_has_cachyos():
    try:
        with open("/etc/pacman.conf") as f:
            return any(line.strip() == "[cachyos]" for line in f)
    except OSError:
        return False


HOST_HAS_CACHYOS = _host_has_cachyos()

# Run as root inside a box. Adds CachyOS's own repo *after* Arch's, so it only
# supplies packages Arch doesn't have and never replaces the box's Arch ones.
# The signing keys and mirror list come from this computer, so the box trusts
# exactly what the computer already trusts.
CACHYOS_SH = r"""
set -e
if grep -q '^\[cachyos\]' /etc/pacman.conf; then
  echo "CachyOS packages are already enabled in this box"; exit 0
fi
cp /run/host/usr/share/pacman/keyrings/cachyos* /usr/share/pacman/keyrings/
# A fresh image may not have set up pacman's key store yet.
pacman-key --list-secret-keys 2>/dev/null | grep -q . || pacman-key --init
pacman-key --populate cachyos
cp /run/host/etc/pacman.d/cachyos-mirrorlist /etc/pacman.d/cachyos-mirrorlist
printf '\n# Added by Boxkeeper: CachyOS packages, listed after Arch'"'"'s own\n[cachyos]\nInclude = /etc/pacman.d/cachyos-mirrorlist\n' >> /etc/pacman.conf
pacman -Sy --noconfirm --needed \
  --overwrite '/etc/pacman.d/cachyos-mirrorlist' --overwrite '/usr/share/pacman/keyrings/cachyos*' \
  cachyos-keyring cachyos-mirrorlist
echo "CachyOS packages enabled"
"""


def enable_cachyos(job, box_name):
    job.step("Adding CachyOS packages to the box")
    job.run(in_box(box_name, ["sudo", "sh", "-c", CACHYOS_SH]))


def box_has_cachyos(box_name):
    """Checks a running box without starting it; None if it isn't running."""
    p = subprocess.run(["podman", "exec", box_name, "grep", "-q", r"^\[cachyos\]",
                        "/etc/pacman.conf"], stdin=subprocess.DEVNULL, capture_output=True)
    return {0: True, 1: False}.get(p.returncode)


def merge_packages(entry, names):
    cur = parse_packages(entry.get_text())
    cur += [n for n in names if n not in cur]
    entry.set_text(" ".join(cur))


def menu_apps():
    """[(appinfo, desktop file path)] for the apps in your app menu, minus
    apps that already live in a box and Boxkeeper itself. Main thread only."""
    apps = []
    for a in Gio.AppInfo.get_all():
        if not a.should_show() or a.get_id() == f"{APP_ID}.desktop":
            continue
        path = a.get_filename() if isinstance(a, Gio.DesktopAppInfo) else None
        cmd = a.get_commandline() or ""
        if not path or "distrobox-enter" in cmd or "distrobox enter" in cmd:
            continue
        apps.append((a, path))
    return sorted(apps, key=lambda t: (t[0].get_display_name() or "").lower())


def packages_for(paths):
    """Which package installed each desktop file: {path: (package or None, why not)}."""
    owners = {}
    native = [p for p in paths if "/flatpak/" not in p]
    if native:
        out = subprocess.run(["pacman", "-Qo", *native], stdin=subprocess.DEVNULL,
                             capture_output=True, text=True).stdout
        for line in out.splitlines():
            m = re.match(r"^(.*) is owned by (\S+) ", line)
            if m:
                owners[m.group(1)] = m.group(2)
    aur = set(subprocess.run(["pacman", "-Qqm"], stdin=subprocess.DEVNULL,
                             capture_output=True, text=True).stdout.split())
    result = {}
    for p in paths:
        pkg = owners.get(p)
        if "/flatpak/" in p:
            result[p] = (None, "Flatpak app: can't be copied into a box")
        elif not pkg:
            result[p] = (None, "Not from a package")
        elif pkg in aur:
            result[p] = (None, f"{pkg} is from the AUR: boxes can't build those yet")
        else:
            result[p] = (pkg, f"Package: {pkg}")
    return result


class AppPicker:
    """Searchable list of the apps on your computer; picking one adds the
    package it came from. Several can be picked at once."""

    def __init__(self, win, on_pick):
        self.on_pick = on_pick
        self.chosen = set()
        self.rows = []  # (row, searchable text)

        self.dlg = Adw.Dialog(title="Pick from your apps", content_width=500,
                              content_height=640)
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.dlg.close())
        self.add_btn = Gtk.Button(label="Add", css_classes=["suggested-action"],
                                  sensitive=False)
        self.add_btn.connect("clicked", self._add)
        hb.pack_start(cancel)
        hb.pack_end(self.add_btn)
        tv.add_top_bar(hb)

        self.search = Gtk.SearchEntry(placeholder_text="Search your apps")
        self.search.connect("search-changed", lambda *_: self.listbox.invalidate_filter())
        search_bar = Gtk.Box(margin_start=12, margin_end=12, margin_top=6, margin_bottom=6)
        self.search.set_hexpand(True)
        search_bar.append(self.search)
        tv.add_top_bar(search_bar)

        self.listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE,
                                   css_classes=["boxed-list"], valign=Gtk.Align.START)
        self.listbox.set_filter_func(self._filter)
        clamp = Adw.Clamp(child=self.listbox, margin_start=12, margin_end=12,
                          margin_top=6, margin_bottom=12)
        tv.set_content(Gtk.ScrolledWindow(child=clamp, vexpand=True))
        self.dlg.set_child(tv)

        loading = Adw.ActionRow(title="Looking at your apps…")
        loading.add_prefix(Adw.Spinner())
        self.listbox.append(loading)
        self.dlg.present(win)
        self.dlg.set_focus(self.search)

        apps = menu_apps()

        def done(owners, err):
            self.listbox.remove(loading)
            if err:
                self.listbox.append(Adw.ActionRow(
                    title="Couldn't read your packages",
                    subtitle=GLib.markup_escape_text(str(err))))
                return
            for app, path in apps:
                self._add_row(app, *owners.get(path, (None, "Not from a package")))

        in_background(lambda: packages_for([p for _, p in apps]), done)

    def _add_row(self, app, pkg, note):
        name = app.get_display_name() or app.get_id() or "?"
        row = Adw.ActionRow(title=GLib.markup_escape_text(name),
                            subtitle=GLib.markup_escape_text(note))
        icon = app.get_icon()
        img = Gtk.Image(pixel_size=32)
        if icon:
            img.set_from_gicon(icon)
        else:
            img.set_from_icon_name("application-x-executable")
        row.add_prefix(img)
        if pkg:
            check = Gtk.CheckButton(valign=Gtk.Align.CENTER)
            check.connect("toggled", self._toggled, pkg)
            row.add_suffix(check)
            row.set_activatable_widget(check)
        else:
            row.set_sensitive(False)
        self.listbox.append(row)
        hay = " ".join(filter(None, (name, app.get_id(), pkg, app.get_description()))).lower()
        self.rows.append((row, hay))

    def _filter(self, row):
        q = self.search.get_text().strip().lower()
        if not q:
            return True
        hay = next((h for r, h in self.rows if r is row), "")
        return all(word in hay for word in q.split())

    def _toggled(self, check, pkg):
        if check.get_active():
            self.chosen.add(pkg)
        else:
            self.chosen.discard(pkg)
        n = len(self.chosen)
        self.add_btn.set_sensitive(n > 0)
        self.add_btn.set_label(f"Add {n}" if n > 1 else "Add")

    def _add(self, *_):
        self.on_pick(sorted(self.chosen))
        self.dlg.close()


def pick_apps_button(win, entry, on_picked=None):
    """The grid button on a package field that opens AppPicker."""
    btn = Gtk.Button(icon_name="view-app-grid-symbolic", valign=Gtk.Align.CENTER,
                     tooltip_text="Pick from the apps on your computer",
                     css_classes=["flat"])

    def picked(names):
        merge_packages(entry, names)
        if on_picked:
            on_picked(names)

    btn.connect("clicked", lambda *_: AppPicker(win, picked))
    return btn


class NewBoxDialog:
    def __init__(self, win):
        self.win = win
        page = Adw.PreferencesPage()

        g = Adw.PreferencesGroup()
        self.name = Adw.EntryRow(title="Name")
        g.add(self.name)
        page.add(g)

        pg = Adw.PreferencesGroup(
            title="Programs",
            description="Package names separated by spaces, e.g. “firefox gimp”. "
                        "Optional: you can also add programs later.")
        self.pkgs = Adw.EntryRow(title="Programs to install")
        self.pkgs.add_suffix(pick_apps_button(win, self.pkgs, self._suggest_name))
        pg.add(self.pkgs)
        page.add(pg)

        opts = Adw.PreferencesGroup(title="Options")
        self.export = Adw.SwitchRow(title="Add its apps to my app menu", active=True)
        self.share = Adw.SwitchRow(
            title="Share my home folder",
            subtitle="Off: the box gets its own home folder in ~/boxes, so its settings stay "
                     "separate and can be deleted along with it.")
        self.image = Adw.EntryRow(title="Container image", text=DEFAULT_IMAGE)
        adv = Adw.ExpanderRow(title="Advanced")
        adv.add_row(self.image)
        self.cachyos = Adw.SwitchRow(
            title="Include CachyOS packages",
            subtitle="Lets the box install packages only CachyOS has, like on your computer",
            active=True, visible=HOST_HAS_CACHYOS)
        opts.add(self.export)
        opts.add(self.cachyos)
        opts.add(self.share)
        opts.add(adv)
        page.add(opts)

        self.error = Gtk.Label(css_classes=["error"], wrap=True, visible=False,
                               margin_top=6)
        g.add(self.error)

        self.dlg = form_dialog("New Box", "Create", page, self.create)
        self.name.connect("changed", lambda *_: self.validate())
        self.share.connect("notify::active", lambda *_: self.validate())
        self.name.connect("entry-activated", lambda *_: self.create())
        self.validate()
        self.dlg.present(win)
        self.name.grab_focus()

    def validate(self):
        name = self.name.get_text().strip()
        msg = None
        if name and not NAME_RE.match(name):
            msg = "Use letters, numbers, dots, dashes and underscores only."
        elif name in self.win.box_names():
            msg = f"A box called “{name}” already exists."
        elif name and not self.share.get_active():
            home = os.path.join(BOXES_DIR, name)
            if os.path.exists(home) and os.listdir(home):
                msg = f"{home} already exists and isn't empty."
        self.error.set_label(msg or "")
        self.error.set_visible(bool(msg))
        self.dlg_ok = bool(name) and not msg
        if hasattr(self, "dlg"):
            self.dlg.action_button.set_sensitive(self.dlg_ok)

    def _suggest_name(self, names):
        """Picking one app for a box with no name yet: name the box after it."""
        if len(names) == 1 and not self.name.get_text().strip():
            self.name.set_text(unique_name(names[0], self.win.box_names()))

    def create(self):
        self.validate()
        if not self.dlg_ok:
            return
        name = self.name.get_text().strip()
        pkgs = parse_packages(self.pkgs.get_text())
        export = self.export.get_active()
        home = None if self.share.get_active() else os.path.join(BOXES_DIR, name)
        image = self.image.get_text().strip() or DEFAULT_IMAGE
        cachyos = HOST_HAS_CACHYOS and self.cachyos.get_active()
        self.dlg.close()

        def work(job):
            argv = ["distrobox", "create", "--yes", "--name", name, "--image", image]
            if home:
                os.makedirs(home, exist_ok=True)
                copy_button_layout(home)
                argv += ["--home", home]
            job.step("Creating the box (the first one downloads Arch, which takes a minute)")
            job.run(argv)
            job.step("Setting up the box")
            job.run(in_box(name, ["true"]))
            if cachyos:
                enable_cachyos(job, name)
            if pkgs:
                install_packages(job, name, pkgs, export)

        self.win.run_job(f"Creating “{name}”", work, select=name,
                         done_msg=f"“{name}” is ready")


def install_packages(job, box_name, pkgs, export):
    before = {p for p, _ in list_box_apps(box_name)} if export else set()
    job.step(f"Installing {', '.join(pkgs)}")
    try:
        job.run(in_box(box_name, ["sudo", "pacman", "-Syu", "--noconfirm", "--needed", *pkgs]))
    except JobFailed as e:
        if "target not found" in str(e) and HOST_HAS_CACHYOS:
            raise JobFailed(f"{e}. If it's a CachyOS package, use “Add CachyOS packages” "
                            "on the box's page first. AUR packages can't be installed "
                            "in a box yet.") from e
        raise
    if not export:
        return
    new = [(p, n) for p, n in list_box_apps(box_name) if p not in before]
    for path, name in new:
        job.step(f"Adding {name} to your app menu")
        job.run(in_box(box_name, ["distrobox-export", "--app", path]), check=False)
    if not new:
        job.log("No new apps with a menu entry were installed.")


# --------------------------------------------------------------------------- #
# AppImages
# --------------------------------------------------------------------------- #

APPIMAGE_KEY = "X-Boxkeeper-AppImage"

# Lists the libraries the AppImage's programs need but neither it nor the box has.
MISSING_LIBS_SH = r"""
d=$1
libdirs=$(find "$d" -name '*.so*' -printf '%h\n' 2>/dev/null | sort -u | tr '\n' :)
find "$d" -type f \( -perm -u+x -o -name '*.so*' \) 2>/dev/null | while read -r f; do
  [ "$(head -c4 "$f" 2>/dev/null)" = "$(printf '\177ELF')" ] || continue
  LD_LIBRARY_PATH="$libdirs" ldd "$f" 2>/dev/null | awk '/=> not found/ {print $1}'
done | sort -u
"""


def appimage_store(box):
    """Where a box's AppImages are unpacked. Inside its own home folder if it has
    one, so they go away with it."""
    if box.shares_home:
        return os.path.join(GLib.get_user_data_dir(), "boxkeeper", "appimages", box.name)
    return os.path.join(box.home, "AppImages")


def appimage_launchers(box_name):
    """[(launcher path, unpacked folder)] for AppImages added to this box."""
    out = []
    for a in exported_apps(box_name):
        folder = a.info.get_string(APPIMAGE_KEY)
        if folder:
            out.append((a.path, folder))
    return out


def remove_tree(job, path):
    try:
        shutil.rmtree(path)
    except FileNotFoundError:
        pass
    except OSError:
        # Files the box's root user made are owned by a sub-UID.
        job.run(["podman", "unshare", "rm", "-rf", path])


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "app"


def install_small(job, box_name, pkgs):
    """Install a few packages without updating the rest of the box.

    Tries the box's current package list first (no refresh, no upgrade). Only if
    those versions are gone from the mirrors does it fall back to a full update,
    since refreshing the list without upgrading can break an Arch system."""
    try:
        job.run(in_box(box_name, ["sudo", "pacman", "-S", "--noconfirm", "--needed", *pkgs]))
    except JobFailed:
        job.log("The box's package list is too old for these, so the box gets "
                "updated first (this can be a large download).")
        job.run(in_box(box_name, ["sudo", "pacman", "-Syu", "--noconfirm", "--needed", *pkgs]))


def add_appimage(job, box, src):
    """Unpack an AppImage into the box and add it to the app menu.

    Unpacking once means it needs no FUSE (which boxes usually can't use) and
    starts as fast as an installed program. Only what the app is missing is
    installed: its programs are checked for libraries neither it nor the box has.
    """
    name = box.name
    store = appimage_store(box)
    os.makedirs(store, exist_ok=True)
    work = os.path.join(store, ".adding-" + slugify(os.path.basename(src)))
    remove_tree(job, work)
    os.makedirs(work)
    try:
        job.step("Copying the AppImage into the box")
        image = os.path.join(work, "app.AppImage")
        shutil.copyfile(src, image)
        os.chmod(image, 0o755)

        job.step("Starting the box")
        job.run(in_box(name, ["true"]))

        job.step("Unpacking the AppImage")
        # Runs the AppImage's own unpacker inside the box, not on your computer.
        rc = job.run(in_box(name, ["sh", "-c", 'cd "$1" && ./app.AppImage --appimage-extract '
                                   '>/dev/null', "sh", work]), check=False)
        root = os.path.join(work, "squashfs-root")
        if rc != 0 or not os.path.exists(os.path.join(root, "AppRun")):
            raise JobFailed("This AppImage couldn't be unpacked. Very old AppImages (type 1) "
                            "aren't supported.")
        os.remove(image)

        # The app's name, icon and menu details from the .desktop file inside it.
        entry = next((os.path.join(root, f) for f in sorted(os.listdir(root))
                      if f.endswith(".desktop")), None)
        kf = GLib.KeyFile()
        title = os.path.basename(src).removesuffix(".AppImage").removesuffix(".appimage")
        exec_code, keep = "", {}
        if entry:
            try:
                kf.load_from_file(entry, GLib.KeyFileFlags.NONE)
                title = kf.get_string("Desktop Entry", "Name")
                old_exec = kf.get_string("Desktop Entry", "Exec")
                exec_code = next((c for c in ("%U", "%u", "%F", "%f") if c in old_exec), "")
            except GLib.Error:
                pass
            for key in ("Comment", "GenericName", "Categories", "MimeType", "StartupWMClass",
                        "Keywords", "Terminal"):
                try:
                    keep[key] = kf.get_value("Desktop Entry", key)
                except GLib.Error:
                    pass
        slug = slugify(title)
        final = os.path.join(store, slug)
        if os.path.exists(final):
            job.step(f"Replacing the earlier copy of {title}")
            remove_tree(job, final)
        os.rename(work, final)
        work = None
        root = os.path.join(final, "squashfs-root")

        icon = "application-x-executable"
        for cand in [os.path.join(root, ".DirIcon")] + sorted(
                os.path.join(root, f) for f in os.listdir(root)
                if f.endswith((".png", ".svg"))):
            if os.path.isfile(cand) and os.path.getsize(cand) > 0:
                ext = ".svg" if open(cand, "rb").read(512).lstrip().startswith((b"<", b"<?xml")) \
                    else ".png"
                icon = os.path.join(final, "icon" + ext)
                shutil.copyfile(cand, icon)
                break

        job.step("Checking for missing libraries")
        missing = run_quiet(in_box(name, ["sh", "-c", MISSING_LIBS_SH, "sh", root])).split()
        if missing:
            job.log("Missing: " + " ".join(missing))
            job.step("Finding packages for the missing libraries")
            job.run(in_box(name, ["sudo", "pacman", "-Fy", "--noconfirm"]))
            pkgs = set()
            for lib in missing:
                found = subprocess.run(in_box(name, ["pacman", "-Fq", lib]), text=True,
                                       capture_output=True, stdin=subprocess.DEVNULL).stdout
                # Prefer the 64-bit package over lib32-…
                cands = [line.split("/")[-1] for line in found.split()]
                cands = [c for c in cands if not c.startswith("lib32-")] or cands
                if cands:
                    pkgs.add(cands[0])
            if pkgs:
                job.step(f"Installing {', '.join(sorted(pkgs))}")
                install_small(job, name, sorted(pkgs))
            still = run_quiet(in_box(name, ["sh", "-c", MISSING_LIBS_SH, "sh", root])).split()
            if still:
                job.log("Still missing (often harmless, for optional features): "
                        + " ".join(still))
        else:
            job.log("Nothing missing.")

        # Fonts are loaded as files, so the library check can't see them, and a new
        # box has none: text would show as empty boxes.
        has_fonts = subprocess.run(
            in_box(name, ["sh", "-c", "find /usr/share/fonts -type f -name '*.[ot]t[fc]' "
                                      "2>/dev/null | grep -q ."]),
            stdin=subprocess.DEVNULL, capture_output=True).returncode == 0
        if not has_fonts:
            job.step("Installing a font (the box has none yet)")
            install_small(job, name, ["ttf-dejavu"])

        job.step(f"Adding {title} to your app menu")
        launcher = os.path.join(APPS_DIR, f"{name}-appimage-{slug}.desktop")
        out = GLib.KeyFile()
        g = "Desktop Entry"
        out.set_string(g, "Type", "Application")
        out.set_string(g, "Name", f"{title} (on {name})")
        out.set_string(g, "Exec", shlex.join(["distrobox", "enter", "-n", name, "--",
                                              os.path.join(root, "AppRun")])
                       + (" " + exec_code if exec_code else ""))
        out.set_string(g, "Icon", icon)
        for key, value in keep.items():
            out.set_value(g, key, value)
        out.set_string(g, APPIMAGE_KEY, final)
        os.makedirs(APPS_DIR, exist_ok=True)
        out.save_to_file(launcher)
        subprocess.run(["update-desktop-database", APPS_DIR], stdin=subprocess.DEVNULL,
                       capture_output=True)
        return title
    finally:
        if work:
            remove_tree(job, work)


class AppImageDialog:
    def __init__(self, win, box):
        self.win, self.box, self.file = win, box, None
        page = Adw.PreferencesPage()
        g = Adw.PreferencesGroup(
            description="The AppImage is copied into the box and unpacked there, so it "
                        "runs with the box's own settings (and its VPN, if it has one). "
                        "Anything it needs that the box doesn't have is installed in the "
                        "box. Deleting the box removes it too. You can delete the file "
                        "you picked afterwards.")
        self.file_row = Adw.ActionRow(title="AppImage", subtitle="None chosen",
                                      activatable=True)
        choose = Gtk.Button(label="Choose…", valign=Gtk.Align.CENTER)
        choose.connect("clicked", lambda *_: self.pick())
        self.file_row.add_suffix(choose)
        self.file_row.set_activatable_widget(choose)
        g.add(self.file_row)
        page.add(g)
        self.dlg = form_dialog(f"Add an AppImage to “{box.name}”", "Add", page, self.add)
        self.dlg.action_button.set_sensitive(False)
        self.dlg.present(win)
        self.pick()

    def pick(self):
        flt = Gtk.FileFilter(name="AppImages")
        flt.add_pattern("*.AppImage")
        flt.add_pattern("*.appimage")
        filters = Gio.ListStore(item_type=Gtk.FileFilter)
        filters.append(flt)
        fd = Gtk.FileDialog(title="Choose an AppImage", filters=filters, default_filter=flt)

        def done(dialog, res):
            try:
                f = dialog.open_finish(res)
            except GLib.Error:
                return  # cancelled
            if f and f.get_path():
                self.file = f.get_path()
                self.file_row.set_subtitle(GLib.markup_escape_text(tilde(self.file)))
                self.dlg.action_button.set_sensitive(True)

        fd.open(self.win, None, done)

    def add(self):
        if not self.file:
            return
        box, src = self.box, self.file
        self.dlg.close()
        self.win.run_job(f"Adding an AppImage to “{box.name}”",
                         lambda job: add_appimage(job, box, src),
                         select=box.name, done_msg="Added to your app menu")


class InstallDialog:
    def __init__(self, win, box):
        self.win, self.box = win, box
        page = Adw.PreferencesPage()

        g = Adw.PreferencesGroup(
            description="Package names separated by spaces. Search below to find names.")
        self.pkgs = Adw.EntryRow(title="Packages to install")
        self.pkgs.add_suffix(pick_apps_button(win, self.pkgs))
        self.export = Adw.SwitchRow(title="Add new apps to my app menu", active=True)
        g.add(self.pkgs)
        g.add(self.export)
        page.add(g)

        sg = Adw.PreferencesGroup(title="Find a package")
        self.search = Adw.EntryRow(title="Search, then press Enter")
        self.search.connect("entry-activated", lambda *_: self.do_search())
        sg.add(self.search)
        page.add(sg)
        self.results = Adw.PreferencesGroup()
        page.add(self.results)
        self._result_rows = []

        self.dlg = form_dialog(f"Install into “{box.name}”", "Install", page, self.install)
        self.dlg.set_content_height(620)
        self.dlg.action_button.set_sensitive(False)
        self.pkgs.connect("changed", lambda *_: self.dlg.action_button.set_sensitive(
            bool(parse_packages(self.pkgs.get_text()))))
        self.dlg.present(win)
        self.pkgs.grab_focus()

    def _clear_results(self):
        for r in self._result_rows:
            self.results.remove(r)
        self._result_rows = []

    def _add_result_row(self, row):
        self.results.add(row)
        self._result_rows.append(row)

    def do_search(self):
        q = self.search.get_text().strip()
        if not q:
            return
        self._clear_results()
        row = Adw.ActionRow(title="Searching…")
        row.add_prefix(Adw.Spinner())
        self._add_result_row(row)

        def done(res, err):
            self._clear_results()
            if err:
                msg = "No packages found" if "exit" in str(err) or not str(err) else str(err)
                self._add_result_row(Adw.ActionRow(title=msg))
                return
            if not res:
                self._add_result_row(Adw.ActionRow(title="No packages found"))
            for r in res:
                row = Adw.ActionRow(title=GLib.markup_escape_text(r["name"]),
                                    subtitle=GLib.markup_escape_text(r["desc"]),
                                    subtitle_lines=2)
                if r["installed"]:
                    row.add_suffix(Gtk.Label(label="Installed", css_classes=["dim-label"]))
                else:
                    btn = Gtk.Button(icon_name="list-add-symbolic", valign=Gtk.Align.CENTER,
                                     tooltip_text="Add to the install list",
                                     css_classes=["flat"])
                    btn.connect("clicked", self._add_pkg, r["name"])
                    row.add_suffix(btn)
                    row.set_activatable_widget(btn)
                self._add_result_row(row)

        in_background(lambda: search_packages(self.box.name, q), done)

    def _add_pkg(self, _btn, name):
        cur = parse_packages(self.pkgs.get_text())
        if name not in cur:
            cur.append(name)
        self.pkgs.set_text(" ".join(cur))

    def install(self):
        pkgs = parse_packages(self.pkgs.get_text())
        if not pkgs:
            return
        export = self.export.get_active()
        name = self.box.name
        self.dlg.close()
        self.win.run_job(f"Installing into “{name}”",
                         lambda job: install_packages(job, name, pkgs, export),
                         select=name, done_msg=f"Installed {', '.join(pkgs)}")


class ChooseAppsDialog:
    """Pick which of the box's installed apps appear in the host app menu."""

    def __init__(self, win, box):
        self.win, self.box = win, box
        self.page = Adw.PreferencesPage()
        self.group = Adw.PreferencesGroup(
            description="Turn on the apps you want in your app menu.")
        self.page.add(self.group)
        loading = Adw.ActionRow(title="Looking for apps in the box…")
        loading.add_prefix(Adw.Spinner())
        self.group.add(loading)
        self.rows = []

        self.dlg = form_dialog(f"Apps in “{box.name}”", "Apply", self.page, self.apply)
        self.dlg.set_content_height(560)
        self.dlg.action_button.set_sensitive(False)
        self.dlg.present(win)

        exported = {a.source for a in exported_apps(box.name)}

        def done(res, err):
            self.group.remove(loading)
            if err:
                self.group.add(Adw.ActionRow(title="Couldn't list apps",
                                             subtitle=GLib.markup_escape_text(str(err))))
                return
            if not res:
                self.group.add(Adw.ActionRow(
                    title="No apps installed yet",
                    subtitle="Install a program first, then come back here."))
                return
            for path, name in res:
                on = os.path.basename(path) in exported
                row = Adw.SwitchRow(title=GLib.markup_escape_text(name), active=on)
                self.group.add(row)
                self.rows.append((row, path, on))
            self.dlg.action_button.set_sensitive(True)

        in_background(lambda: list_box_apps(box.name), done)

    def apply(self):
        changes = [(path, row.get_active()) for row, path, was in self.rows
                   if row.get_active() != was]
        name = self.box.name
        self.dlg.close()
        if not changes:
            return

        def work(job):
            for path, add in changes:
                app = os.path.basename(path).removesuffix(".desktop")
                if add:
                    job.step(f"Adding {app} to your app menu")
                    job.run(in_box(name, ["distrobox-export", "--app", path]))
                else:
                    job.step(f"Removing {app} from your app menu")
                    job.run(in_box(name, ["distrobox-export", "--app", path, "--delete"]),
                            check=False)
                    leftover = os.path.join(APPS_DIR, f"{name}-{os.path.basename(path)}")
                    if os.path.exists(leftover):
                        os.remove(leftover)

        self.win.run_job("Updating your app menu", work, select=name,
                         done_msg="App menu updated")


class DuplicateDialog:
    def __init__(self, win, box):
        self.win, self.box = win, box
        page = Adw.PreferencesPage()
        g = Adw.PreferencesGroup(
            description=f"Makes an independent copy of “{box.name}” with all its programs. "
                        f"“{box.name}” is stopped while it's copied.")
        self.name = Adw.EntryRow(title="Name of the copy",
                                 text=unique_name(f"{box.name}-copy", win.box_names()))
        self.copy_home = Adw.SwitchRow(
            title="Copy its settings and data too",
            subtitle=("Off: the copy starts with a fresh, empty home folder."
                      if not box.shares_home else
                      "Not available: this box uses your own home folder."),
            active=not box.shares_home, sensitive=not box.shares_home)
        self.export = Adw.SwitchRow(title="Add the copy's apps to my app menu", active=True)
        self.error = Gtk.Label(css_classes=["error"], wrap=True, visible=False, margin_top=6)
        for w in (self.name, self.copy_home, self.export):
            g.add(w)
        g.add(self.error)
        page.add(g)

        self.dlg = form_dialog(f"Duplicate “{box.name}”", "Duplicate", page, self.go)
        self.name.connect("changed", lambda *_: self.validate())
        self.name.connect("entry-activated", lambda *_: self.go())
        self.validate()
        self.dlg.present(win)

    def validate(self):
        name = self.name.get_text().strip()
        msg = None
        if name and not NAME_RE.match(name):
            msg = "Use letters, numbers, dots, dashes and underscores only."
        elif name in self.win.box_names():
            msg = f"A box called “{name}” already exists."
        elif name and os.path.exists(os.path.join(BOXES_DIR, name)):
            msg = f"{os.path.join(BOXES_DIR, name)} already exists."
        self.error.set_label(msg or "")
        self.error.set_visible(bool(msg))
        self.ok = bool(name) and not msg
        self.dlg.action_button.set_sensitive(self.ok)

    def go(self):
        self.validate()
        if not self.ok:
            return
        src = self.box
        new = self.name.get_text().strip()
        copy_home = self.copy_home.get_active() and not src.shares_home
        export = self.export.get_active()
        sources = [a.source for a in exported_apps(src.name)]
        home = os.path.join(BOXES_DIR, new)
        self.dlg.close()

        def work(job):
            job.step(f"Stopping “{src.name}”")
            job.run(["distrobox", "stop", "--yes", src.name])
            os.makedirs(BOXES_DIR, exist_ok=True)
            if copy_home:
                job.step("Copying settings and data")
                # podman unshare keeps the ownership of files the box's root created.
                job.run(["podman", "unshare", "cp", "-a", "--reflink=auto", src.home, home])
            else:
                os.makedirs(home)
            copy_button_layout(home)
            job.step("Copying the box and its programs")
            job.run(["distrobox", "create", "--yes", "--clone", src.name,
                     "--name", new, "--home", home])
            job.step("Setting up the copy")
            job.run(in_box(new, ["true"]))
            if export:
                for s in sources:
                    job.step(f"Adding {s.removesuffix('.desktop')} to your app menu")
                    job.run(in_box(new, ["distrobox-export", "--app",
                                         f"/usr/share/applications/{s}"]), check=False)

        self.win.run_job(f"Duplicating “{src.name}”", work, select=new,
                         done_msg=f"“{new}” is ready")


def confirm_delete(win, box):
    can_rm_home = not box.shares_home and safe_to_delete(box.home)
    body = ("This removes the box, every program installed in it, and its entries in "
            "your app menu.")
    if box.shares_home:
        body += "\n\nThis box uses your own home folder, which won't be touched."
    dlg = Adw.AlertDialog(heading=f"Delete “{box.name}”?", body=body)
    dlg.add_response("cancel", "Cancel")
    dlg.add_response("delete", "Delete")
    dlg.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
    dlg.set_default_response("cancel")
    dlg.set_close_response("cancel")

    check = None
    if can_rm_home:
        check = Gtk.CheckButton(active=True)
        lbl = Gtk.Label(label=f"Also delete its home folder\n{box.home} (measuring…)",
                        wrap=True, xalign=0)
        check.set_child(lbl)
        dlg.set_extra_child(check)
        in_background(lambda: dir_size(box.home), lambda n, _e: lbl.set_label(
            f"Also delete its home folder\n{box.home} ({human_size(n or 0)})"))

    def on_response(_d, resp):
        if resp != "delete":
            return
        rm_home = bool(check and check.get_active())
        name, home = box.name, box.home
        image = box.image_id if box.is_clone_image else None

        appimages = appimage_launchers(name)
        store = appimage_store(box) if box.shares_home else None

        def work(job):
            if appimages or store:
                job.step("Removing its AppImages")
                for launcher, folder in appimages:
                    if os.path.exists(launcher):
                        os.remove(launcher)
                    if not rm_home or box.shares_home:
                        remove_tree(job, folder)
                if store:
                    remove_tree(job, store)
            job.step("Removing the box")
            job.run(["distrobox", "rm", "--force", name])
            if image:
                job.step("Removing the image left over from duplicating")
                job.run(["podman", "rmi", image], check=False)
            if rm_home:
                job.step(f"Deleting {home}")
                try:
                    shutil.rmtree(home)
                except OSError:
                    # Files the box's root user made are owned by a sub-UID.
                    job.run(["podman", "unshare", "rm", "-rf", home])

        win.run_job(f"Deleting “{name}”", work, done_msg=f"Deleted “{name}”")

    dlg.connect("response", on_response)
    dlg.present(win)
    return dlg


# --------------------------------------------------------------------------- #
# Per-box VPN (boxvpn inside a box that has its own network)
# --------------------------------------------------------------------------- #

def short_error(err):
    lines = [ln.strip() for ln in str(err).splitlines() if ln.strip()]
    return (lines[-1] if lines else "unknown error").removeprefix("boxvpn: ")


class VpnGroup(Adw.PreferencesGroup):
    def __init__(self, win, box):
        super().__init__(title="VPN",
                         description="Only this box goes through the VPN. While the VPN "
                                     "is off, the box has no internet.")
        self.win, self.box = win, box
        self.servers = box.vpn_servers()
        self._connected = False
        self._busy = False

        self.switch = Adw.SwitchRow(title="VPN")
        self.server_row = Adw.ComboRow(title="Server", model=Gtk.StringList.new(self.servers))
        current = box.vpn_current()
        if current in self.servers:
            self.server_row.set_selected(self.servers.index(current))
        self.auto_row = Adw.SwitchRow(title="Connect when the box starts",
                                      active=box.vpn_autoconnect)
        folder = Adw.ActionRow(title="Server configs",
                               subtitle=GLib.markup_escape_text(
                                   f"{tilde(box.vpn_dir)} (WireGuard .conf files)"),
                               activatable=True)
        folder.add_suffix(Gtk.Image(icon_name="folder-open-symbolic"))
        folder.connect("activated", lambda *_: win._open_folder(box.vpn_dir))
        for row in (self.switch, self.server_row, self.auto_row, folder):
            self.add(row)

        self._switch_handler = self.switch.connect("notify::active", self._on_toggle)
        self.server_row.connect("notify::selected", self._on_server)
        self.auto_row.connect("notify::active", self._on_auto)

        if not box.own_network:
            self._set_state(False, "This box shares your computer's network, so a VPN "
                                   "here wouldn't stay separate")
            self.switch.set_sensitive(False)
            self.server_row.set_sensitive(False)
        elif not self.servers:
            self._set_state(False, "Add a server config first")
            self.switch.set_sensitive(False)
        else:
            self.refresh()

    def _selected_server(self):
        i = self.server_row.get_selected()
        return self.servers[i] if 0 <= i < len(self.servers) else ""

    def _set_state(self, connected, subtitle):
        self._connected = connected
        self.switch.handler_block(self._switch_handler)
        self.switch.set_active(connected)
        self.switch.handler_unblock(self._switch_handler)
        self.switch.set_subtitle(GLib.markup_escape_text(subtitle))

    def refresh(self, recheck=False):
        if not self.box.running:
            self._set_state(False, "The box is stopped. "
                            + ("It connects when the box starts."
                               if self.box.vpn_autoconnect else "Turn this on to connect."))
            return
        self.switch.set_subtitle("Checking…")

        def done(out, err):
            if err:
                self._set_state(False, f"Couldn't check: {short_error(err)}")
                return
            st = dict(ln.split("=", 1) for ln in out.splitlines() if "=" in ln)
            connected = st.get("connected") == "yes"
            server = st.get("server") or self._selected_server()
            if st.get("direct_route") == "yes":
                text = "Warning: the kill switch isn't active. Restart the box."
            elif connected:
                age = st.get("handshake_age")
                text = f"Connected to {server}" + (
                    f" · last contact {age}s ago" if age else
                    " · waiting for the server to answer")
                if not age and not recheck:
                    GLib.timeout_add_seconds(3, lambda: (self.refresh(recheck=True), False)[1])
            else:
                text = "Off: this box is offline"
            self._set_state(connected, text)

        in_background(lambda: run_quiet(in_box(self.box.name, ["sudo", "-n", "boxvpn",
                                                               "status"])), done)

    def _run(self, args, doing):
        self._busy = True
        self.switch.set_sensitive(False)
        self.server_row.set_sensitive(False)
        self.switch.set_subtitle(doing)

        def done(_out, err):
            self._busy = False
            self.switch.set_sensitive(True)
            self.server_row.set_sensitive(True)
            if err:
                self.win.toast(short_error(err))
            self.box.state = "running"  # enter starts a stopped box
            self.refresh()

        in_background(lambda: run_quiet(in_box(self.box.name,
                                               ["sudo", "-n", "boxvpn", *args])), done)

    def _on_toggle(self, row, _pspec):
        if self._busy:
            return
        if row.get_active():
            server = self._selected_server()
            self._run(["up", server], f"Connecting to {server}…")
        else:
            self._run(["down"], "Disconnecting…")

    def _on_server(self, _row, _pspec):
        if self._connected and not self._busy:
            server = self._selected_server()
            self._run(["up", server], f"Switching to {server}…")

    def _on_auto(self, row, _pspec):
        flag = os.path.join(self.box.vpn_dir, ".no-autoconnect")
        try:
            if row.get_active():
                if os.path.exists(flag):
                    os.remove(flag)
            else:
                open(flag, "w").close()
        except OSError as e:
            self.win.toast(f"Couldn't change it: {e.strerror}")


# --------------------------------------------------------------------------- #
# Main window
# --------------------------------------------------------------------------- #

class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Boxkeeper",
                         default_width=980, default_height=700)
        self.boxes = []
        self.selected = None
        self.busy = False
        self._polling = False
        self._snap = None
        self._sidebar_names = []

        self.toasts = Adw.ToastOverlay()
        self.split = Adw.NavigationSplitView(min_sidebar_width=220, max_sidebar_width=300)

        # Sidebar
        sb = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        add = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="New box")
        add.connect("clicked", lambda *_: NewBoxDialog(self))
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Refresh")
        refresh.connect("clicked", lambda *_: self.refresh())
        hb.pack_start(add)
        hb.pack_end(refresh)
        sb.add_top_bar(hb)
        self.listbox = Gtk.ListBox(css_classes=["navigation-sidebar"])
        self.listbox.connect("row-selected", self._on_row_selected)
        sb.set_content(Gtk.ScrolledWindow(child=self.listbox, vexpand=True))
        self.split.set_sidebar(Adw.NavigationPage(title="Boxes", child=sb))

        # Content
        self.content_tv = Adw.ToolbarView()
        self.content_tv.add_top_bar(Adw.HeaderBar())
        self.content_page = Adw.NavigationPage(title="Boxkeeper", child=self.content_tv)
        self.split.set_content(self.content_page)

        self.toasts.set_child(self.split)
        self.set_content(self.toasts)

        bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 640sp"))
        bp.add_setter(self.split, "collapsed", True)
        self.add_breakpoint(bp)

        self._show_status("Loading…", "", spinner=True)
        self.refresh()
        GLib.timeout_add_seconds(4, self._poll)

    # ---- helpers ---------------------------------------------------------- #

    def box_names(self):
        return {b.name for b in self.boxes}

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=3))

    def _show_status(self, title, desc, icon=None, spinner=False, button=None):
        sp = Adw.StatusPage(title=title, description=desc)
        if spinner:
            sp.set_paintable(Adw.SpinnerPaintable(widget=sp))
        elif icon:
            sp.set_icon_name(icon)
        if button:
            sp.set_child(button)
        self.content_page.set_title("Boxkeeper")
        self.content_tv.set_content(sp)

    # ---- loading ---------------------------------------------------------- #

    def refresh(self, select=None):
        if select:
            self.selected = select

        def done(res, err):
            self._snap = None
            in_background(snapshot, lambda s, _e: setattr(self, "_snap", s))
            if err:
                self.boxes = []
                self._fill_sidebar()
                self._show_status("Can't talk to podman", str(err), "dialog-error-symbolic")
                return
            self.boxes = res
            self._fill_sidebar()

        in_background(list_boxes, done)

    def _poll(self):
        if self.busy or self._polling or self._snap is None:
            return True
        self._polling = True

        def done(snap, _err):
            self._polling = False
            if not self.busy and snap != self._snap:
                self.refresh()

        in_background(snapshot, done)
        return True

    def _fill_sidebar(self):
        self._sidebar_names = []
        self.listbox.remove_all()
        for b in self.boxes:
            row = Gtk.Box(spacing=10, margin_top=6, margin_bottom=6)
            dot = Gtk.Label(label="●", css_classes=["success" if b.running else "dim-label"],
                            tooltip_text="Running" if b.running else "Stopped")
            texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            texts.append(Gtk.Label(label=b.name, xalign=0, ellipsize=Pango.EllipsizeMode.END,
                                   css_classes=["heading"]))
            n = len(exported_apps(b.name))
            sub = ("Running" if b.running else "Stopped") + (
                f" · {n} app{'s' if n != 1 else ''}" if n else "")
            texts.append(Gtk.Label(label=sub, xalign=0, css_classes=["caption", "dim-label"]))
            row.append(dot)
            row.append(texts)
            self.listbox.append(row)
            self._sidebar_names.append(b.name)

        if not self.boxes:
            self.selected = None
            btn = Gtk.Button(label="Create a box", halign=Gtk.Align.CENTER,
                             css_classes=["pill", "suggested-action"])
            btn.connect("clicked", lambda *_: NewBoxDialog(self))
            self._show_status(
                "No boxes yet",
                "A box is a separate copy of Arch Linux where you can install programs. "
                "Deleting a box removes everything in it.",
                "package-x-generic-symbolic", button=btn)
            return

        name = self.selected if self.selected in self._sidebar_names else self._sidebar_names[0]
        idx = self._sidebar_names.index(name)
        self.listbox.select_row(self.listbox.get_row_at_index(idx))

    def _on_row_selected(self, _lb, row):
        if row is None:
            return
        name = self._sidebar_names[row.get_index()]
        self.selected = name
        box = next((b for b in self.boxes if b.name == name), None)
        if box:
            self._show_box(box)
            self.split.set_show_content(True)

    # ---- box page --------------------------------------------------------- #

    def _show_box(self, box):
        self.content_page.set_title(box.name)
        page = Adw.PreferencesPage()

        # Apps
        apps_g = Adw.PreferencesGroup(title="Apps")
        btns = Gtk.Box(spacing=6)
        inst = Gtk.Button(label="Install…", css_classes=["suggested-action"])
        inst.connect("clicked", lambda *_: InstallDialog(self, box))
        choose = Gtk.Button(label="Choose apps…", tooltip_text="Pick which apps show in your menu")
        choose.connect("clicked", lambda *_: ChooseAppsDialog(self, box))
        appimg = Gtk.Button(label="Add AppImage…",
                            tooltip_text="Copy an AppImage into this box and add it to "
                                         "your app menu")
        appimg.connect("clicked", lambda *_: AppImageDialog(self, box))
        btns.append(choose)
        btns.append(appimg)
        btns.append(inst)
        apps_g.set_header_suffix(btns)
        apps = exported_apps(box.name)
        for a in apps:
            row = Adw.ActionRow(title=GLib.markup_escape_text(app_display_name(a, box.name)),
                                activatable=True)
            icon = a.info.get_icon()
            img = Gtk.Image(pixel_size=32)
            if icon:
                img.set_from_gicon(icon)
            else:
                img.set_from_icon_name("application-x-executable")
            row.add_prefix(img)
            is_appimage = bool(a.info.get_string(APPIMAGE_KEY))
            rm = Gtk.Button(icon_name="list-remove-symbolic", valign=Gtk.Align.CENTER,
                            tooltip_text="Remove this AppImage from the box" if is_appimage
                            else "Remove from app menu (keeps it installed)",
                            css_classes=["flat"])
            rm.connect("clicked", self._unexport, box, a)
            run = Gtk.Button(label="Open", valign=Gtk.Align.CENTER)
            run.connect("clicked", self._launch, a)
            row.connect("activated", self._launch, a)
            row.add_suffix(rm)
            row.add_suffix(run)
            apps_g.add(row)
        if not apps:
            apps_g.add(Adw.ActionRow(
                title="No apps in your menu yet",
                subtitle="Use Install… or Add AppImage… to add a program, or Choose apps… "
                         "if it's already installed."))
        page.add(apps_g)
        if box.has_vpn:
            page.add(VpnGroup(self, box))

        # Box
        g = Adw.PreferencesGroup(title="Box")
        run_row = Adw.SwitchRow(title="Running", active=box.running,
                                subtitle="Stopping frees memory; apps start it again "
                                         "when opened.")
        run_row.connect("notify::active", self._toggle_running, box)
        g.add(run_row)

        term = Adw.ActionRow(title="Terminal", subtitle="Open a shell inside this box",
                             activatable=True)
        term.add_suffix(Gtk.Image(icon_name="utilities-terminal-symbolic"))
        term.connect("activated", lambda *_: self._open_terminal(box))
        g.add(term)

        home = Adw.ActionRow(
            title="Home folder",
            subtitle=GLib.markup_escape_text(
                tilde(box.home) + (" (shared with you)" if box.shares_home else "")),
            activatable=True)
        home.add_suffix(Gtk.Image(icon_name="folder-open-symbolic"))
        home.connect("activated", lambda *_: self._open_folder(box.home))
        g.add(home)

        upd = Adw.ActionRow(title="Update programs",
                            subtitle="Update everything installed in this box", activatable=True)
        upd.add_suffix(Gtk.Image(icon_name="emblem-synchronizing-symbolic"))
        upd.connect("activated", lambda *_: self._update(box))
        g.add(upd)

        if HOST_HAS_CACHYOS:
            cachy = Adw.ActionRow(title="Add CachyOS packages",
                                  subtitle="Let this box install packages only CachyOS has",
                                  activatable=True)
            cachy_icon = Gtk.Image(icon_name="list-add-symbolic")
            cachy.add_suffix(cachy_icon)
            cachy.connect("activated", lambda *_: self.run_job(
                f"Adding CachyOS packages to “{box.name}”",
                lambda job: enable_cachyos(job, box.name),
                select=box.name, done_msg="CachyOS packages added"))
            g.add(cachy)

            def checked(has, _err):
                if has:
                    cachy.set_title("CachyOS packages")
                    cachy.set_subtitle("Enabled: this box can install CachyOS packages")
                    cachy.set_activatable(False)
                    cachy_icon.set_from_icon_name("object-select-symbolic")

            if box.running:
                in_background(lambda: box_has_cachyos(box.name), checked)

        disk = Adw.ActionRow(title="Disk usage", subtitle="Measuring…")
        g.add(disk)
        img_row = Adw.ActionRow(title="Image", subtitle=GLib.markup_escape_text(box.image),
                                subtitle_selectable=True)
        g.add(img_row)
        page.add(g)

        # Manage
        m = Adw.PreferencesGroup()
        dup = Adw.ButtonRow(title="Duplicate…", start_icon_name="edit-copy-symbolic")
        dup.connect("activated", lambda *_: DuplicateDialog(self, box))
        delete = Adw.ButtonRow(title="Delete…", start_icon_name="user-trash-symbolic",
                               css_classes=["destructive-action"])
        delete.connect("activated", lambda *_: confirm_delete(self, box))
        m.add(dup)
        m.add(delete)
        page.add(m)

        self.content_tv.set_content(page)
        self._measure(box, disk)

    def _measure(self, box, row):
        def work():
            out = run_quiet(["podman", "container", "inspect", "--size",
                             "--format", "{{.SizeRw}}", box.name]).strip()
            programs = int(out) if out.isdigit() else 0
            home = None if box.shares_home else dir_size(box.home)
            return programs, home

        def done(res, err):
            if err:
                row.set_subtitle("Unknown")
                return
            programs, home = res
            text = f"Programs: {human_size(programs)}"
            if home is not None:
                text += f" · Home folder: {human_size(home)}"
            row.set_subtitle(text)

        in_background(work, done)

    # ---- actions ---------------------------------------------------------- #

    def run_job(self, title, func, select=None, done_msg=None):
        self.busy = True
        dlg = ProgressDialog(title)
        dlg.present(self)
        job = Job(dlg)

        def finished(_res, err):
            self.busy = False
            if err:
                dlg.finish(err)
            else:
                dlg.finish(None)
                GLib.timeout_add(700, lambda: (dlg.close(), False)[1])
                if done_msg:
                    self.toast(done_msg)
            self.refresh(select=select)

        in_background(lambda: func(job), finished)

    def _toggle_running(self, row, _pspec, box):
        start = row.get_active()
        row.set_sensitive(False)
        self.busy = True
        argv = in_box(box.name, ["true"]) if start else ["distrobox", "stop", "--yes", box.name]
        self.toast(f"{'Starting' if start else 'Stopping'} “{box.name}”…")

        def done(_res, err):
            self.busy = False
            if err:
                self.toast(f"Couldn't {'start' if start else 'stop'} “{box.name}”")
            self.refresh()

        in_background(lambda: run_quiet(argv), done)

    def _update(self, box):
        self.run_job(f"Updating “{box.name}”",
                     lambda job: (job.step("Updating all programs"), job.run(in_box(
                         box.name, ["sudo", "pacman", "-Syu", "--noconfirm"]))),
                     select=box.name, done_msg=f"“{box.name}” is up to date")

    def _launch(self, _w, app):
        try:
            app.info.launch([], None)
            self.toast(f"Opening {app.info.get_name()}…")
        except GLib.Error as e:
            self.toast(f"Couldn't open it: {e.message}")

    def _unexport(self, _btn, box, app):
        path = f"/usr/share/applications/{app.source}"
        folder = app.info.get_string(APPIMAGE_KEY)
        if folder:
            def remove(job):
                job.step(f"Removing {app_display_name(app, box.name)}")
                if os.path.exists(app.path):
                    os.remove(app.path)
                remove_tree(job, folder)

            self.run_job("Removing the AppImage", remove, select=box.name,
                         done_msg=f"Removed {app_display_name(app, box.name)}")
            return

        def work(job):
            job.step(f"Removing {app_display_name(app, box.name)} from your app menu")
            job.run(in_box(box.name, ["distrobox-export", "--app", path, "--delete"]),
                    check=False)
            if os.path.exists(app.path):
                os.remove(app.path)

        self.run_job("Updating your app menu", work, select=box.name,
                     done_msg="Removed from your app menu")

    def _open_terminal(self, box):
        argv = find_terminal(["distrobox", "enter", box.name])
        if not argv:
            self.toast("No terminal app found")
            return
        subprocess.Popen(argv, start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _open_folder(self, path):
        Gtk.FileLauncher(file=Gio.File.new_for_path(path)).launch(self, None, None)


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def do_activate(self):
        Gtk.Window.set_default_icon_name(APP_ID)
        win = self.get_active_window() or Window(self)
        win.present()


if __name__ == "__main__":
    raise SystemExit(App().run(None))

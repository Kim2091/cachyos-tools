#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Helper for Taskbar Preview Cycle: volume, unread counts, and key release.

KWin scripts can't talk to the sound server or notice that a key was released,
so this small D-Bus service does it for them. It starts when the script first asks for it. All arguments are
strings, because numbers change type on their way out of a KWin script.
"""
import json
import os
import socket
import struct
import subprocess
from concurrent.futures import ThreadPoolExecutor

from gi.repository import Gio, GLib

try:
    from gi.repository import GioUnix
    DesktopAppInfo = GioUnix.DesktopAppInfo
except (ImportError, AttributeError):  # older PyGObject
    DesktopAppInfo = Gio.DesktopAppInfo

NAME = "io.github.Kim2091.TaskbarPreview"
PATH = "/io/github/Kim2091/TaskbarPreview"
XML = f"""<node><interface name="{NAME}">
  <method name="Info">
    <arg name="pids" type="s" direction="in"/><arg name="app" type="s" direction="in"/>
    <arg name="json" type="s" direction="out"/></method>
  <method name="SetVolume">
    <arg name="ids" type="s" direction="in"/><arg name="percent" type="s" direction="in"/></method>
  <method name="SetMuted">
    <arg name="ids" type="s" direction="in"/><arg name="muted" type="s" direction="in"/></method>
  <method name="WaitForRelease"><arg name="result" type="s" direction="out"/></method>
  <method name="Quit"/>
</interface></node>"""

FULL = 65536          # PulseAudio's 100%
loop = GLib.MainLoop()
# One thread, so changes stay in order and a slow sound server never delays the rest.
sound = ThreadPoolExecutor(1)
badges = {}           # desktop file name -> {"count": n, "count-visible": bool}
matched_by_pid = set()


def pactl(*args):
    return subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=3,
                          env={**os.environ, "LC_ALL": "C.UTF-8"}, check=True).stdout


def streams():
    out = []
    for s in json.loads(pactl("-f", "json", "list", "sink-inputs") or "[]"):
        props = s.get("properties", {})
        volumes = [c["value"] for c in s.get("volume", {}).values()]
        if not volumes:
            continue
        out.append({"id": s["index"], "muted": s["mute"], "volumes": volumes,
                    "pid": int(props.get("application.process.id") or 0),
                    "name": props.get("application.name", ""),
                    "portal": props.get("pipewire.access.portal.app_id", "")})
    return out


def parent_pid(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return int(f.read().rpartition(")")[2].split()[1])
    except (OSError, ValueError, IndexError):
        return -1


def app_names(app):
    names = {app.lower()}
    try:
        names.add(DesktopAppInfo.new(app + ".desktop").get_name().lower())
    except (TypeError, AttributeError):
        pass  # no such desktop file
    return names - {""}


def match(all_streams, pids, app):
    """The same order Plasma's task manager uses: portal id, process, name."""
    found = [s for s in all_streams if app and s["portal"] == app]
    if found:
        return found
    direct = [s for s in all_streams if s["pid"] in pids and not s["portal"]]
    found = direct or [s for s in all_streams if s["pid"] and parent_pid(s["pid"]) in pids]
    if found:
        matched_by_pid.add(app)
        return found
    # Only by name if this app's sound could never be tied to a process:
    # otherwise a silent second copy would show the first one's volume.
    if app in matched_by_pid:
        return []
    names = app_names(app)
    return [s for s in all_streams if s["name"].lower() in names]


def info(pids, app):
    result = {"app": app, "ids": "", "volume": 0, "muted": False, "badge": 0}
    badge = badges.get(app, {})
    if badge.get("count-visible"):
        result["badge"] = badge.get("count", 0)
    try:
        mine = match(streams(), {int(p) for p in pids.split(",") if int(p) > 0}, app)
    except (OSError, ValueError, subprocess.SubprocessError):
        mine = []
    if mine:
        result["ids"] = ",".join(str(s["id"]) for s in mine)
        result["volume"] = round(max(max(s["volumes"]) for s in mine) * 100 / FULL)
        result["muted"] = all(s["muted"] for s in mine)
    return json.dumps(result)


def set_volume(ids, percent):
    target = max(0, min(100, round(float(percent)))) * FULL / 100
    wanted = {int(i) for i in ids.split(",")}
    mine = [s for s in streams() if s["id"] in wanted]
    loudest = max((max(s["volumes"]) for s in mine), default=0)
    for s in mine:
        # Keep the balance between streams and between left and right.
        new = [round(v / loudest * target) if loudest else round(target) for v in s["volumes"]]
        pactl("set-sink-input-volume", str(s["id"]), *map(str, new))
        pactl("set-sink-input-mute", str(s["id"]), "1" if target == 0 else "0")


def set_muted(ids, muted):
    for i in ids.split(","):
        pactl("set-sink-input-mute", str(int(i)), "1" if muted == "1" else "0")


class ReleaseWait:
    """Calls done("released") once Meta, Alt and Ctrl are all up.

    Uses KWin's keystate protocol, which reports whether modifier keys are held
    and nothing about other keys. Connects for one wait only. Gives up with
    "held" before D-Bus would time out; the script then asks again.
    """
    WATCHED = {3, 4, 6}   # alt, control, meta
    PRESSED = 3
    DISPLAY, REGISTRY, LISTED, KEYSTATE, FETCHED = 1, 2, 3, 4, 5

    def __init__(self, done):
        self.done, self.buffer, self.held = done, b"", set()
        self.fetched = self.bound = False
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
        try:
            self.sock.connect(os.path.join(os.environ["XDG_RUNTIME_DIR"],
                                           os.environ.get("WAYLAND_DISPLAY") or "wayland-0"))
            self.send(self.DISPLAY, 1, struct.pack("=I", self.REGISTRY))   # get_registry
            self.send(self.DISPLAY, 0, struct.pack("=I", self.LISTED))     # sync
        except OSError:
            self.sock.close()
            raise
        self.watch = GLib.io_add_watch(self.sock.fileno(), GLib.PRIORITY_HIGH,
                                       GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self.on_data)
        self.timeout = GLib.timeout_add(20000, self.finish, "held")

    def send(self, obj, opcode, payload=b""):
        self.sock.sendall(struct.pack("=II", obj, (8 + len(payload)) << 16 | opcode) + payload)

    def finish(self, result):
        GLib.source_remove(self.watch)
        GLib.source_remove(self.timeout)
        self.sock.close()
        self.done(result)
        return GLib.SOURCE_REMOVE

    def on_data(self, *_):
        try:
            data = self.sock.recv(65536)
            self.buffer += data
            while len(self.buffer) >= 8:
                obj, word = struct.unpack_from("=II", self.buffer)
                size = word >> 16
                if size < 8 or len(self.buffer) < size:
                    break
                self.on_event(obj, word & 0xffff, self.buffer[8:size])
                self.buffer = self.buffer[size:]
        except (OSError, struct.error):
            data = b""
        if not data:
            self.finish("unavailable")
        elif self.fetched and not self.held:
            self.finish("released")
        return GLib.SOURCE_CONTINUE

    def on_event(self, obj, opcode, data):
        if obj == self.DISPLAY and opcode == 0:
            raise OSError("Wayland error")
        if obj == self.REGISTRY and opcode == 0:
            name, length = struct.unpack_from("=II", data)
            interface = data[8:8 + length]
            if interface == b"org_kde_kwin_keystate\0":
                version = min(5, struct.unpack("=I", data[-4:])[0])
                padded = interface.ljust((length + 3) & ~3, b"\0")
                self.send(self.REGISTRY, 0, struct.pack("=II", name, length) + padded
                          + struct.pack("=II", version, self.KEYSTATE))    # bind
                self.send(self.KEYSTATE, 0)                                # fetchStates
                self.send(self.DISPLAY, 0, struct.pack("=I", self.FETCHED))
                self.bound = True
        elif obj == self.LISTED and not self.bound:
            raise OSError("this KWin doesn't report modifier keys")
        elif obj == self.KEYSTATE and opcode == 0:
            key, state = struct.unpack("=II", data)
            if key in self.WATCHED:
                (self.held.add if state == self.PRESSED else self.held.discard)(key)
        elif obj == self.FETCHED:
            self.fetched = True


def sound_call(method, args, invocation):
    """Runs on the sound thread; the answer goes out from the main one."""
    try:
        if method == "Info":
            result = GLib.Variant("(s)", (info(*args),))
        else:
            (set_volume if method == "SetVolume" else set_muted)(*args)
            result = None
        GLib.idle_add(lambda: invocation.return_value(result) and False)
    except Exception as e:  # always answer, or the script would wait for nothing
        message = str(e)
        GLib.idle_add(lambda: invocation.return_dbus_error(NAME + ".Error", message) and False)


def on_call(_conn, _sender, _path, _iface, method, params, invocation):
    if method == "WaitForRelease":
        try:
            ReleaseWait(lambda result: invocation.return_value(GLib.Variant("(s)", (result,))))
        except (KeyError, OSError) as e:
            invocation.return_dbus_error(NAME + ".Error", str(e))
    elif method == "Quit":   # used by the installer, so an update takes effect
        invocation.return_value(None)
        GLib.idle_add(loop.quit)
    else:
        sound.submit(sound_call, method, params.unpack(), invocation)


def on_badge(_conn, _sender, _path, _iface, _signal, params):
    uri, props = params.unpack()
    app = uri.removeprefix("application://").removesuffix(".desktop")
    badges.setdefault(app, {}).update(
        {k: v for k, v in props.items() if k in ("count", "count-visible")})


def main():
    node = Gio.DBusNodeInfo.new_for_xml(XML)

    def on_bus(conn, _name):
        conn.register_object(PATH, node.interfaces[0], on_call, None, None)
        conn.signal_subscribe(None, "com.canonical.Unity.LauncherEntry", "Update",
                              None, None, Gio.DBusSignalFlags.NONE, on_badge)

    Gio.bus_own_name(Gio.BusType.SESSION, NAME, Gio.BusNameOwnerFlags.NONE,
                     on_bus, None, lambda *_: loop.quit())
    loop.run()


if __name__ == "__main__":
    main()

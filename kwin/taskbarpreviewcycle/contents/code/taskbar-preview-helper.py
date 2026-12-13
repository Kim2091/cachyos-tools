#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sound and badge helper for Taskbar Preview Cycle.

KWin scripts can't talk to the sound server, so this small D-Bus service does
it for them. It starts when the script first asks for it. All arguments are
strings, because numbers change type on their way out of a KWin script.
"""
import json
import os
import subprocess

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
</interface></node>"""

FULL = 65536          # PulseAudio's 100%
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


def on_call(_conn, _sender, _path, _iface, method, params, invocation):
    try:
        if method == "Info":
            invocation.return_value(GLib.Variant("(s)", (info(*params.unpack()),)))
            return
        (set_volume if method == "SetVolume" else set_muted)(*params.unpack())
        invocation.return_value(None)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        invocation.return_dbus_error(NAME + ".Error", str(e))


def on_badge(_conn, _sender, _path, _iface, _signal, params):
    uri, props = params.unpack()
    app = uri.removeprefix("application://").removesuffix(".desktop")
    badges.setdefault(app, {}).update(
        {k: v for k, v in props.items() if k in ("count", "count-visible")})


def main():
    loop = GLib.MainLoop()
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

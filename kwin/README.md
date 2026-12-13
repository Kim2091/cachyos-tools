# KWin plugins

Three add-ons for KDE Plasma 6 that make the desktop behave more like Windows
11 and Firefox.

- [Autoscroll](#autoscroll): middle-click scrolling in every app
- [Taskbar Preview Cycle](#taskbar-preview-cycle): window previews for
  Meta+1 … 9 and for hovering the taskbar
- [Windows 11 Style](#windows-11-style): an Alt+Tab switcher with live previews

## Autoscroll

Middle-click autoscroll, like in Firefox or on Windows, for every app. Hold the
middle button and move the mouse, and the window under it scrolls; the further
you move, the faster it goes. It runs inside KWin, so it works in any app that
can scroll, even ones with no autoscroll of their own.

![Autoscroll settings](../screenshots/autoscroll-settings.png)

- **Smart mode** (the default): a quick middle-click still does what it
  normally does (close a tab, open a link in a new tab, paste). Middle-press and
  drag scrolls while you hold the button. Middle-press, hold still for a moment,
  then release, and autoscroll stays on until you click.
- **Click mode:** every middle-click turns autoscroll on, exactly like Firefox.
- It keeps scrolling the part of the window you clicked, even when the cursor
  moves over something else.
- Any click or the scroll wheel stops it.
- It's skipped in fullscreen windows and in games that lock the mouse, and in
  any app you list in the settings. Firefox and LibreWolf are on that list by
  default, because they have their own.

Change these in **Autoscroll Settings** in your app menu. Changes apply
straight away, and are saved in the `[Autoscroll]` section of
`~/.config/kwinrc`.

### Install

This one is compiled, and KWin plugins only work with the KWin version they
were built for. The installer builds it and adds a pacman hook that rebuilds it
after every KWin update. If a rebuild ever fails, the hook removes the plugin,
so KWin keeps working and you just lose autoscroll until it's fixed.

You need the build tools:

```sh
sudo pacman -S --needed base-devel cmake extra-cmake-modules
```

Then, from the top folder of this repo (keep the folder afterwards: the
rebuild hook uses it):

```sh
./install.sh autoscroll      # asks for your password; installs system-wide
./uninstall.sh autoscroll    # removes it again
```

Log out and back in after either one.

It's for Arch-based distros (the rebuild hook is a pacman hook). It was written
for and tested with KWin 6.8 on Wayland.

## Taskbar Preview Cycle

A KWin script for Meta+1 … Meta+9 (the keys that open taskbar entry 1 … 9):

- If the app has one window, it opens or focuses it, like Plasma's own
  shortcut.
- If the app has several windows, a strip of their live previews appears above
  the taskbar icon. Each press of the same key moves to the next window.
- The strip closes when you let go of Meta. If you moved the mouse onto it
  first, it stays until the mouse leaves.
- Click a preview to switch to that window, or middle-click it to close the
  window. Each preview also has minimize, maximize and close buttons in its top
  right corner. The strip stays up while the mouse is over it, so you can close
  several in a row. All of this works with the Meta key still held down.
- If the app already has focus, the first press only shows the strip; the next
  press switches.

Resting the mouse on a taskbar icon shows the same strip, also for a single
window. It replaces Plasma's own hover pane and does what that one does:

- Cover, title, artist and previous / play / next while the app plays music or
  video.
- A mute button and volume slider while the app makes sound.
- The unread count, for apps that report one.
- Right-click a preview for the window menu.

Tooltips of pinned apps that aren't running, the clock and the system tray stay
Plasma's own.

It works through Plasma's task manager, so it keeps your real taskbar order,
including pinned apps.

**Setup:**
1. Install it (below), then enable it in System Settings → Window Management →
   KWin Scripts.
2. In System Settings → Keyboard → Shortcuts, under **Plasma**, remove
   Meta+1 … Meta+9 from "Activate Task Manager Entry 1 … 9". Under **KWin**,
   check that "Taskbar Preview Cycle 1 … 9" have them.
3. Right-click the taskbar → Configure Icons-only Task Manager → Behavior, and
   set "Clicking grouped task" to **Cycles through tasks**. On the Appearance
   page of the same window, turn off the window previews shown when hovering, so
   Plasma doesn't draw its own hidden behind the strip.

The volume controls need `python-gobject` and `pactl` (package `libpulse`), and
a small helper that `./install.sh kwin` registers. A KWin script can't reach the
sound server itself or notice that a key was released; without the helper you
get no volume or unread counts, and the strip closes after 1.5 seconds instead
of when you let go of Meta. For that, the helper asks KWin whether Meta, Alt or
Ctrl are held, only while the strip is in use. It can't see any other keys.

To keep the strip for the keyboard only, run this and log out and back in:

```sh
kwriteconfig6 --file kwinrc --group Script-taskbarpreviewcycle --key ShowOnHover false
```

After updating from an older version, log out and back in: until then KWin
keeps running the old copy it has in memory.

## Windows 11 Style

An Alt+Tab window switcher: a centred panel with one tile per window, each
showing the app icon and title above a live preview. Tiles keep the window's
shape and wrap onto more rows when there are many, and it follows your light or
dark colour scheme. Arrow keys move around, clicking a tile switches to it, and
hovering shows a close button.

**Setup:** install it (below), then pick **Windows 11 Style** in System
Settings → Window Management → Task Switcher → Visualization.

## Installing Taskbar Preview Cycle and Windows 11 Style

From the top folder of this repo:

```sh
./install.sh kwin      # installs both for your user
./uninstall.sh kwin    # removes them again
```

Or download a single one from the
[Releases page](https://github.com/Kim2091/cachyos-tools/releases) and install
it with:

```sh
kpackagetool6 -t KWin/Script -i taskbarpreviewcycle-1.3.0.kwinscript
kpackagetool6 -t KWin/WindowSwitcher -i w11_style-1.0.0.tar.gz
```

The single file for Taskbar Preview Cycle doesn't register its helper, so use
`./install.sh kwin` if you want volume controls, unread counts, and the strip
closing when you let go of Meta.

## License

GPL-2.0-or-later (see [LICENSE](LICENSE)), like KWin itself.

# KWin plugins

Two small add-ons for KDE Plasma 6 that make the taskbar and Alt+Tab behave
more like Windows 11.

## Taskbar Preview Cycle

A KWin script for Meta+1 … Meta+9 (the keys that open taskbar entry 1 … 9):

- If the app has one window, it opens or focuses it, like Plasma's own
  shortcut.
- If the app has several windows, a strip of their live previews appears above
  the taskbar icon, and each press of the same key moves to the next window.
  You can also click a preview.
- If the app already has focus, the first press only shows the strip; the next
  press switches.

It works through Plasma's task manager, so it keeps your real taskbar order,
including pinned apps.

**Setup:**
1. Install it (below), then enable it in System Settings → Window Management →
   KWin Scripts.
2. In System Settings → Keyboard → Shortcuts, under **Plasma**, remove
   Meta+1 … Meta+9 from "Activate Task Manager Entry 1 … 9". Under **KWin**,
   check that "Taskbar Preview Cycle 1 … 9" have them.
3. Right-click the taskbar → Configure Icons-only Task Manager → Behavior, and
   set "Clicking grouped task" to **Cycles through tasks**.

## Windows 11 Style

An Alt+Tab window switcher: a centred panel with one tile per window, each
showing the app icon and title above a live preview. Tiles keep the window's
shape and wrap onto more rows when there are many. It follows your light or
dark colour scheme. Arrow keys move around, clicking a tile switches to it, and
hovering shows a close button.

**Setup:** install it (below), then pick **Windows 11 Style** in System
Settings → Window Management → Task Switcher → Visualization.

## Install

From the AUR:

```sh
paru -S kwin-scripts-taskbar-preview-cycle kwin-switcher-w11-style
```

From the KDE Store: in System Settings, use **Get New…** on the KWin Scripts
page or the Task Switcher page, and search for the name.

Or from this repo, for your user only:

```sh
./install.sh kwin
```

## License

GPL-2.0-or-later (see [LICENSE](LICENSE)), like KWin itself.

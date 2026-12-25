# cachyos-tools

[![Support me on Ko-fi](https://img.shields.io/badge/Ko--fi-Support%20me-72A4F2?style=for-the-badge&logo=kofi&logoColor=white)](https://ko-fi.com/J3J3BCC3L)
[![Support me on Patreon](https://img.shields.io/badge/Patreon-Support%20me-F96854?style=for-the-badge&logo=patreon&logoColor=white)](https://www.patreon.com/c/sparkles1)

Small desktop apps and KDE Plasma add-ons for Linux, made on CachyOS. The
apps are written in Python (GTK 4 / libadwaita, and Qt 6 for Batch Name Edit)
and work on other Arch-based distros too (Task Monitor, GPU Launcher and Batch
Name Edit on any Linux).

## [Task Monitor](taskmon/)

A Windows Task Manager–style system monitor: processes grouped into apps and
background tasks, with CPU, memory, disk, network, GPU and sensor graphs.

![Task Monitor's Performance tab](screenshots/taskmon.png)

## [GPU Launcher](gpu-launcher/)

Runs a program on the GPU you pick (for example the integrated GPU instead of
the dedicated one), and can add it to your app menu that way.

![GPU Launcher](screenshots/gpu-launcher.png)

## [Boxkeeper](boxkeeper/)

Keeps programs in separate, fully deletable Distrobox containers, with an
optional per-box VPN with a kill switch.

![Boxkeeper showing a box with its own VPN](screenshots/boxkeeper.png)

## [Batch Name Edit](batch-name-edit/)

Renames many files and folders at once, with a preview of every new name, undo,
and recovery after a crash. It never overwrites or deletes anything. Qt 6, with
Dolphin right-click entries and a command-line tool.

![Batch Name Edit](screenshots/batch-name-edit.png)

## [KWin plugins](kwin/)

For KDE Plasma 6:

- **Autoscroll:** middle-click scrolling in every app, like in Firefox or on
  Windows.
- **Taskbar Preview Cycle:** Meta+1 … 9, or hovering a taskbar icon, shows
  previews of an app's windows. Switch, close and resize windows from there, and
  control its music and volume.
- **Windows 11 Style:** a Windows 11-style Alt+Tab switcher with live window
  previews.

## [Ark Archives](ark-archives/)

Plugins that make KDE's Ark, and Dolphin's Extract menu, handle archives
better: they ask again after a wrong password, open more zip files, report
failed unpacking instead of claiming success, and can create zstd `.7z` files.

## Requirements

Task Monitor, GPU Launcher and Boxkeeper need Python 3.10+, PyGObject, GTK 4
and libadwaita (1.6+ for Boxkeeper):

```sh
sudo pacman -S --needed python-gobject gtk4 libadwaita
```

Each tool's README lists anything else it needs (Task Monitor needs
`python-psutil`; Boxkeeper needs `distrobox` and `podman`; Batch Name Edit
needs Python 3.12+, `pyside6` and `python-regex`; Autoscroll and
Ark Archives need build tools).

## Install

```sh
git clone https://github.com/Kim2091/cachyos-tools
cd cachyos-tools
./install.sh                      # the four apps
./install.sh taskmon boxkeeper    # or just some
./install.sh kwin                 # Taskbar Preview Cycle + Windows 11 Style
./install.sh autoscroll           # Autoscroll (asks for your password)
./install.sh ark-archives         # Ark Archives
```

Remove any of them with `./uninstall.sh` and the same names. Your settings,
Boxkeeper's boxes and Batch Name Edit's history and presets are kept.

Everything installs for your user only, into `~/.local`, except Autoscroll,
which is a compiled KWin plugin and goes into `/usr`.

AUR packages are on the way.

## Releases

Each tool has its own version and its own
[releases](https://github.com/Kim2091/cachyos-tools/releases), tagged
`<name>-<version>` (for example `taskmon-1.0.1`). The KWin scripts' releases
also have a ready-to-install file attached.

## License

[MIT](LICENSE), except the KWin plugins ([license](kwin/LICENSE)) and Ark
Archives ([license](ark-archives/LICENSE)), which are GPL-2.0-or-later like
KWin and Ark themselves.

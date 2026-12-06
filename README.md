# cachyos-tools

[![Support me on Ko-fi](https://img.shields.io/badge/Ko--fi-Support%20me-72A4F2?style=for-the-badge&logo=kofi&logoColor=white)](https://ko-fi.com/J3J3BCC3L)
[![Support me on Patreon](https://img.shields.io/badge/Patreon-Support%20me-F96854?style=for-the-badge&logo=patreon&logoColor=white)](https://www.patreon.com/c/sparkles1)

Small desktop apps and KDE Plasma add-ons for Linux, made on CachyOS. The
apps are GTK 4 / libadwaita, written in Python, and work on other Arch-based
distros too (Task Monitor and GPU Launcher on any Linux).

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

## [KWin plugins](kwin/)

For KDE Plasma 6:

- **Autoscroll:** middle-click scrolling in every app, like in Firefox or on
  Windows.
- **Taskbar Preview Cycle:** Meta+1 … 9 show previews of an app's windows
  above its taskbar icon and step through them, like on Windows.
- **Windows 11 Style:** a Windows 11-style Alt+Tab switcher with live window
  previews.

## Requirements

The three apps need Python 3.10+, PyGObject, GTK 4 and libadwaita (1.6+ for
Boxkeeper):

```sh
sudo pacman -S --needed python-gobject gtk4 libadwaita
```

Each tool's README lists anything else it needs (Task Monitor needs
`python-psutil`; Boxkeeper needs `distrobox` and `podman`; Autoscroll needs
build tools).

## Install

```sh
git clone https://github.com/Kim2091/cachyos-tools
cd cachyos-tools
./install.sh                      # the three apps
./install.sh taskmon boxkeeper    # or just some
./install.sh kwin                 # Taskbar Preview Cycle + Windows 11 Style
./install.sh autoscroll           # Autoscroll (asks for your password)
```

Remove any of them with `./uninstall.sh` and the same names. Your settings and
Boxkeeper's boxes are kept.

Everything installs for your user only, into `~/.local`, except Autoscroll,
which is a compiled KWin plugin and goes into `/usr`.

AUR packages are on the way.

## Releases

Each tool has its own version and its own
[releases](https://github.com/Kim2091/cachyos-tools/releases), tagged
`<name>-<version>` (for example `taskmon-1.0.1`). The KWin scripts' releases
also have a ready-to-install file attached.

## License

[MIT](LICENSE), except the KWin plugins, which are
[GPL-2.0-or-later](kwin/LICENSE) like KWin itself.

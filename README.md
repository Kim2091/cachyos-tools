# cachyos-tools

Small desktop apps for Linux, made on CachyOS. They're GTK 4 / libadwaita
apps written in Python, and they work on other Arch-based distros too (Task
Monitor and GPU Launcher on any Linux).

| Tool | What it does |
|---|---|
| [Task Monitor](taskmon/) | A Windows Task Manager–style system monitor: processes grouped into apps and background tasks, with CPU, memory, disk, network, GPU and sensor graphs. |
| [GPU Launcher](gpu-launcher/) | Runs a program on the GPU you pick (for example the integrated GPU instead of the dedicated one), and can add it to your app menu that way. |
| [Boxkeeper](boxkeeper/) | Keeps programs in separate, fully deletable Distrobox containers, with an optional per-box VPN with a kill switch. |

## Requirements

Python 3.10+, PyGObject, GTK 4 and libadwaita 1.5+:

```sh
sudo pacman -S --needed python-gobject gtk4 libadwaita
```

Each tool's README lists anything else it needs (Task Monitor needs
`python-psutil`; Boxkeeper needs `distrobox` and `podman`).

## Install

```sh
git clone https://github.com/Kim2091/cachyos-tools
cd cachyos-tools
./install.sh                      # all three
./install.sh taskmon boxkeeper    # or just some
```

Everything installs for your user only, into `~/.local`, and appears in your
app menu.
